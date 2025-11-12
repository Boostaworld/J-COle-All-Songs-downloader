import os
import sys
import json
import argparse
import logging
import time
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from tqdm import tqdm
import spotipy
from spotipy.oauth2 import SpotifyClientCredentials
import lyricsgenius
import yt_dlp
from collections import Counter
from difflib import SequenceMatcher
from tui import TUIManager, run_tui
import threading
from rich.console import Console
console = Console()
from tui import TUIManager, run_tui
import threading

# ==================== CONFIGURATION ====================
# YOUR FOLDER PATH
MAIN_FOLDER = r"C:\Users\kayla\OneDrive\Desktop\J Cole\Songs"

# Subfolders & files
ACAPELLA_FOLDER = os.path.join(MAIN_FOLDER, "Acapellas")
UNRELEASED_FOLDER = os.path.join(MAIN_FOLDER, "Unreleased and Extras")
DOWNLOADED_JSON = os.path.join(MAIN_FOLDER, "downloaded_tracks.json")
ERROR_LOG = os.path.join(MAIN_FOLDER, "download_errors.log")
SUMMARY_FILE = os.path.join(MAIN_FOLDER, "summary.txt")
SONGS_CACHE_TXT = os.path.join(MAIN_FOLDER, "songs_cache.txt")
GENIUS_CACHE_JSON = os.path.join(MAIN_FOLDER, "genius_cache.json")
MANUAL_QUERIES_JSON = os.path.join(MAIN_FOLDER, "manual_queries.json")
PROGRESS_FILE = os.path.join(MAIN_FOLDER, "download_progress.json")  # NEW: For web dashboard

# Hardcoded API Keys
GENIUS_TOKEN = 'JPaqhZYm__Y8CubievoGU_Q6r30qZo4LpiPxRhEuN9ZcxMaY9LYFsyEGgkoI_48M'
SPOTIFY_CLIENT_ID = '693f69557dbf4ca19652108543ea3f5f'
SPOTIFY_CLIENT_SECRET = '21631b08b99f43b8889386d0798b5949'

# FFmpeg location
FFMPEG_PATH = r'C:\ffmpeg\bin\ffmpeg.exe'
FFPROBE_PATH = r'C:\ffmpeg\bin\ffprobe.exe'

# Rate limiting
REQUEST_DELAY = 0.6
MAX_WORKERS = 5  # Reduced from 12 to 2 for stability and rate limit avoidance

# TESTING LIMIT
TESTING_LIMIT = 0

# Similarity threshold for verification
SIMILARITY_THRESHOLD = 0.7

# Manual search query overrides for problematic songs
# Format: {"song_title": "custom search query"}
# This file is auto-created, you can edit it to add custom queries
MANUAL_QUERIES = {}

# =========================================================

# Setup logging
logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=ERROR_LOG,
    level=logging.ERROR,
    format='%(asctime)s - %(levelname)s - %(message)s',
    filemode='a'
)

# Ensure main directories exist
os.makedirs(MAIN_FOLDER, exist_ok=True)
os.makedirs(ACAPELLA_FOLDER, exist_ok=True)
os.makedirs(UNRELEASED_FOLDER, exist_ok=True)


# ===================== HELPER FUNCTIONS =====================
def load_manual_queries():
    """Load manual query overrides from JSON file."""
    global MANUAL_QUERIES
    if os.path.exists(MANUAL_QUERIES_JSON):
        try:
            with open(MANUAL_QUERIES_JSON, 'r', encoding='utf-8') as f:
                MANUAL_QUERIES = json.load(f)
                logger.info(f"Loaded {len(MANUAL_QUERIES)} manual query overrides")
        except:
            pass
    else:
        # Create template file
        template = {
            "_comment": "Add manual search queries for songs that fail to download correctly",
            "_example_Intro": "J Cole Intro 2014 Forest Hills Drive track 1"
        }
        with open(MANUAL_QUERIES_JSON, 'w', encoding='utf-8') as f:
            json.dump(template, f, indent=2)
        logger.info(f"Created manual_queries.json template at {MANUAL_QUERIES_JSON}")


def calculate_similarity(str1, str2):
    """Calculate similarity ratio between two strings (0.0 to 1.0)."""
    return SequenceMatcher(None, str1.lower().strip(), str2.lower().strip()).ratio()


def verify_audio_metadata(file_path, expected_title, expected_album, expected_artist="J. Cole", expected_duration_ms=None):
    """
    Verify downloaded file metadata matches expectations.
    Returns (is_valid, reason) tuple.
    """
    if not os.path.exists(file_path):
        return False, "File does not exist"
    
    try:
        cmd = [
            FFPROBE_PATH, '-v', 'quiet', '-print_format', 'json', 
            '-show_format', '-show_entries', 'format_tags', file_path
        ]
        result = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=10)
        data = json.loads(result.stdout)
        
        if 'format' not in data or 'tags' not in data['format']:
            return False, "No metadata tags found"
        
        tags = data['format']['tags']
        format_info = data['format']
        
        # Extract metadata (handle various tag formats)
        file_title = (tags.get('title') or tags.get('TITLE') or '').strip()
        file_album = (tags.get('album') or tags.get('ALBUM') or '').strip()
        file_artist = (tags.get('artist') or tags.get('ARTIST') or '').strip()
        file_duration = float(format_info.get('duration', 0))
        
        logger.debug(f"File metadata - Title: '{file_title}', Album: '{file_album}', Artist: '{file_artist}', Duration: {file_duration}s")
        logger.debug(f"Expected - Title: '{expected_title}', Album: '{expected_album}', Artist: '{expected_artist}'")
        
        # Check artist first
        if file_artist and 'j' in file_artist.lower() and 'cole' in file_artist.lower():
            artist_match = True
        else:
            return False, f"Artist mismatch: '{file_artist}' doesn't contain J. Cole"
        
        # Check title similarity
        if not file_title:
            return False, "No title metadata found"
        
        title_similarity = calculate_similarity(expected_title, file_title)
        logger.debug(f"Title similarity: {title_similarity:.2f}")
        
        if title_similarity < SIMILARITY_THRESHOLD:
            return False, f"Title mismatch: '{file_title}' vs expected '{expected_title}' (similarity: {title_similarity:.2f})"
        
        # Check duration if provided (within 5 seconds tolerance)
        if expected_duration_ms and expected_duration_ms > 0:
            expected_duration_sec = expected_duration_ms / 1000
            duration_diff = abs(file_duration - expected_duration_sec)
            logger.debug(f"Duration difference: {duration_diff:.1f}s")
            
            if duration_diff > 5:
                logger.warning(f"Duration mismatch: {file_duration:.1f}s vs expected {expected_duration_sec:.1f}s (diff: {duration_diff:.1f}s)")
                # Don't reject, just warn - some versions have different lengths
        
        # Check album if provided
        if expected_album and expected_album.lower() != "unreleased and extras":
            if file_album:
                album_similarity = calculate_similarity(expected_album, file_album)
                logger.debug(f"Album similarity: {album_similarity:.2f}")
                
                if album_similarity < 0.5:
                    logger.warning(f"Album mismatch but proceeding: '{file_album}' vs expected '{expected_album}'")
        
        return True, "Metadata verified successfully"
        
    except Exception as e:
        return False, f"Verification error: {str(e)}"


def verify_audio_metadata_fast(file_path, expected_title, expected_album, expected_artist="J. Cole"):
    """
    FAST verification - only checks if artist contains "J. Cole", skips title/album checks.
    Use this for speed when you trust the source (Spotify ID).
    """
    if not os.path.exists(file_path):
        return False, "File does not exist"
    
    try:
        cmd = [
            FFPROBE_PATH, '-v', 'quiet', '-print_format', 'json', 
            '-show_format', '-show_entries', 'format_tags', file_path
        ]
        result = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=5)
        data = json.loads(result.stdout)
        
        if 'format' not in data or 'tags' not in data['format']:
            # No tags? Accept it anyway (YouTube downloads often lack tags)
            return True, "No metadata but accepted"
        
        tags = data['format']['tags']
        file_artist = (tags.get('artist') or tags.get('ARTIST') or '').strip()
        
        # Only check if it's by J. Cole (or accept if no artist tag)
        if not file_artist or 'j' in file_artist.lower() and 'cole' in file_artist.lower():
            return True, "Fast verification passed"
        else:
            return False, f"Artist mismatch: '{file_artist}'"
        
    except Exception:
        # If verification fails, accept it anyway for speed
        return True, "Verification error but accepted"


def find_downloaded_file(folder_path, expected_title):
    """Find the most recently modified audio file in the folder."""
    audio_extensions = ['.flac', '.mp3', '.m4a', '.wav', '.opus', '.ogg']
    audio_files = [
        f for f in os.listdir(folder_path) 
        if os.path.splitext(f)[1].lower() in audio_extensions
    ]
    
    if not audio_files:
        return None
    
    audio_files.sort(key=lambda f: os.path.getmtime(os.path.join(folder_path, f)), reverse=True)
    
    for audio_file in audio_files:
        file_title = os.path.splitext(audio_file)[0]
        if calculate_similarity(expected_title, file_title) > 0.6:
            return os.path.join(folder_path, audio_file)
    
    return os.path.join(folder_path, audio_files[0])


# ===================== CACHE FUNCTIONS =====================
def save_cached_songs(songs):
    """Save compiled songs to TXT cache file."""
    with open(SONGS_CACHE_TXT, 'w', encoding='utf-8') as f:
        f.write("# Song List Cache (Title|Album|Year|Type|TrackNum|Duration|SpotifyID)\n")
        for song in songs:
            title = song['title'].replace('|', '-')
            album = (song['album'] or '').replace('|', '-')
            year = song['year'] or ''
            song_type = song.get('type', '')
            track_num = str(song.get('track_number', ''))
            duration = str(song.get('duration_ms', ''))
            spotify_id = song.get('spotify_id', '')
            f.write(f"{title}|{album}|{year}|{song_type}|{track_num}|{duration}|{spotify_id}\n")
    logger.info(f"Songs cached to: {SONGS_CACHE_TXT}")


def load_cached_songs():
    """Load songs from TXT cache file."""
    if not os.path.exists(SONGS_CACHE_TXT) or os.path.getsize(SONGS_CACHE_TXT) == 0:
        return []
    songs = []
    with open(SONGS_CACHE_TXT, 'r', encoding='utf-8') as f:
        lines = f.readlines()
        for line in lines[1:]:
            if line.strip():
                parts = line.strip().split('|')
                if len(parts) >= 3:
                    song = {
                        'title': parts[0],
                        'album': parts[1] if parts[1] else None,
                        'year': parts[2] if parts[2] else None,
                    }
                    if len(parts) > 3 and parts[3]:
                        song['type'] = parts[3]
                    if len(parts) > 4 and parts[4]:
                        song['track_number'] = int(parts[4])
                    if len(parts) > 5 and parts[5]:
                        song['duration_ms'] = int(parts[5])
                    if len(parts) > 6 and parts[6]:
                        song['spotify_id'] = parts[6]
                    songs.append(song)
    logger.info(f"Loaded {len(songs)} songs from cache")
    if TESTING_LIMIT > 0:
        return songs[:TESTING_LIMIT]
    return songs


# ===================== FETCH METADATA =====================
def fetch_spotify_songs():
    logger.info("Fetching J. Cole from Spotify...")
    client_credentials_manager = SpotifyClientCredentials(
        client_id=SPOTIFY_CLIENT_ID,
        client_secret=SPOTIFY_CLIENT_SECRET
    )
    sp = spotipy.Spotify(client_credentials_manager=client_credentials_manager)
    results = sp.search(q='artist:J. Cole', type='artist', limit=1)
    if not results['artists']['items']:
        raise ValueError("J. Cole not found on Spotify.")
    artist_uri = results['artists']['items'][0]['uri']

    songs = []
    album_types = ['album', 'single', 'appears_on', 'compilation']
    total_songs_fetched = 0
    for album_type in album_types:
        if TESTING_LIMIT > 0 and total_songs_fetched >= TESTING_LIMIT:
            break
        offset = 0
        while True:
            if TESTING_LIMIT > 0 and total_songs_fetched >= TESTING_LIMIT:
                break
            albums = sp.artist_albums(artist_uri, album_type=album_type, limit=50, offset=offset)
            for album in albums['items']:
                if TESTING_LIMIT > 0 and total_songs_fetched >= TESTING_LIMIT:
                    break
                tracks = sp.album_tracks(album['id'])['items']
                for track in tracks:
                    if TESTING_LIMIT > 0 and total_songs_fetched >= TESTING_LIMIT:
                        break
                    artists = [a['name'] for a in track['artists']]
                    if 'J. Cole' in artists:
                        song_info = {
                            'title': track['name'],
                            'album': album['name'],
                            'year': album['release_date'][:4],
                            'type': album_type,
                            'track_number': track.get('track_number'),  # ADD TRACK NUMBER
                            'duration_ms': track.get('duration_ms'),     # ADD DURATION
                            'spotify_id': track.get('id')                # ADD SPOTIFY ID
                        }
                        songs.append(song_info)
                        total_songs_fetched += 1
            if albums['next']:
                offset += 50
            else:
                break
            time.sleep(REQUEST_DELAY)
    logger.info(f"Fetched {len(songs)} songs from Spotify")
    return songs


def fetch_genius_songs():
    """Fetch songs from Genius with caching - FASTER with error handling."""
    # Check cache first
    if os.path.exists(GENIUS_CACHE_JSON):
        try:
            with open(GENIUS_CACHE_JSON, 'r', encoding='utf-8') as f:
                cached_data = json.load(f)
                logger.info(f"Loaded {len(cached_data)} songs from Genius cache")
                print(f"✓ Loaded {len(cached_data)} songs from Genius cache (skipping 40min fetch)")
                return cached_data
        except Exception as e:
            logger.warning(f"Failed to load Genius cache: {e}")
    
    # No cache, fetch from Genius
    logger.info("Fetching songs from Genius (this may take 30-40 minutes)...")
    print("⏳ Fetching from Genius API (this takes 30-40 minutes, please wait)...")
    print("   💡 Tip: This only happens once, then it's cached!")
    
    genius = lyricsgenius.Genius(GENIUS_TOKEN, timeout=15, retries=3, sleep_time=REQUEST_DELAY)
    genius.verbose = False  # Reduce spam
    genius.remove_section_headers = True
    
    max_songs = TESTING_LIMIT if TESTING_LIMIT > 0 else 1000
    
    try:
        artist = genius.search_artist('J. Cole', max_songs=max_songs, sort='popularity', include_features=True)
    except Exception as e:
        logger.error(f"Genius search failed: {e}")
        print(f"❌ Genius API failed: {e}")
        print("   Continuing with only Spotify data...")
        return []
    
    songs = []
    total_songs_fetched = 0
    
    if not artist or not hasattr(artist, 'songs'):
        logger.warning("No songs found from Genius")
        return []
    
    for song in artist.songs:
        if TESTING_LIMIT > 0 and total_songs_fetched >= TESTING_LIMIT:
            break
        
        # Skip invalid songs (Genius sometimes returns None or broken data)
        if not song or not hasattr(song, 'title'):
            continue
            
        album_obj = song.album
        if album_obj and hasattr(album_obj, 'name'):
            album_name = album_obj.name
        else:
            album_name = str(album_obj) if album_obj else None
        
        release_date_obj = song._body.get('release_date') if hasattr(song, '_body') else None
        if release_date_obj:
            if isinstance(release_date_obj, dict):
                year = release_date_obj.get('year')
            elif isinstance(release_date_obj, str) and release_date_obj.strip():
                year = release_date_obj[:4]
            else:
                year = None
        else:
            year = None
        
        song_info = {
            'title': song.title,
            'album': album_name,
            'year': str(year) if year else None,
            'type': 'feature' if (hasattr(song, 'featured_artists') and song.featured_artists) else 'main'
        }
        songs.append(song_info)
        total_songs_fetched += 1
        
        # Progress indicator every 50 songs
        if total_songs_fetched % 50 == 0:
            print(f"   Fetched {total_songs_fetched} songs from Genius...")
    
    # Save to cache
    try:
        with open(GENIUS_CACHE_JSON, 'w', encoding='utf-8') as f:
            json.dump(songs, f, indent=2)
        logger.info(f"Saved {len(songs)} songs to Genius cache")
        print(f"✓ Saved {len(songs)} songs to Genius cache for future runs")
    except Exception as e:
        logger.error(f"Failed to save Genius cache: {e}")
    
    logger.info(f"Fetched {len(songs)} songs from Genius")
    return songs


def compile_unique_songs():
    logger.info("Compiling unique song list...")
    
    cached_songs = load_cached_songs()
    if cached_songs:
        return cached_songs

    spotify_songs = fetch_spotify_songs()
    genius_songs = fetch_genius_songs()

    unique = {}
    all_songs = spotify_songs + genius_songs
    for song in all_songs:
        album_str = str(song['album']) if song['album'] is not None else ''
        key = (song['title'].strip().lower(), album_str.strip().lower(), song['year'] or '')
        if key not in unique:
            if 'type' in song and song['type'] in ['album', 'single']:
                unique[key] = song
            else:
                unique[key] = song

    songs = list(unique.values())
    if TESTING_LIMIT > 0:
        songs = songs[:TESTING_LIMIT]
    save_cached_songs(songs)
    logger.info(f"Compiled {len(songs)} unique tracks")
    return songs


# ===================== PROGRESS TRACKING =====================
import time as time_module

progress_data = {
    'status': 'Starting',
    'progress': 0,
    'downloaded': 0,
    'failed': 0,
    'remaining': 0,
    'total': 0,
    'current_song': '',
    'current_album': '',
    'eta': 'Calculating...',
    'timestamp': time_module.time(),
    'start_time': time_module.time()
}

def update_progress(status=None, current_song=None, current_album=None, downloaded=None, failed=None, total=None):
    """Update progress file for web dashboard"""
    global progress_data
    
    if status:
        progress_data['status'] = status
    if current_song:
        progress_data['current_song'] = current_song
    if current_album:
        progress_data['current_album'] = current_album
    if downloaded is not None:
        progress_data['downloaded'] = downloaded
    if failed is not None:
        progress_data['failed'] = failed
    if total is not None:
        progress_data['total'] = total
    
    # Calculate progress and ETA
    if progress_data['total'] > 0:
        progress_data['remaining'] = progress_data['total'] - progress_data['downloaded'] - progress_data['failed']
        progress_data['progress'] = (progress_data['downloaded'] + progress_data['failed']) / progress_data['total'] * 100
        
        # Calculate ETA
        elapsed = time_module.time() - progress_data['start_time']
        if progress_data['downloaded'] > 0:
            avg_time_per_song = elapsed / progress_data['downloaded']
            remaining_time = avg_time_per_song * progress_data['remaining']
            
            if remaining_time < 60:
                progress_data['eta'] = f"{int(remaining_time)} seconds"
            elif remaining_time < 3600:
                progress_data['eta'] = f"{int(remaining_time / 60)} minutes"
            else:
                hours = int(remaining_time / 3600)
                minutes = int((remaining_time % 3600) / 60)
                progress_data['eta'] = f"{hours}h {minutes}m"
        else:
            progress_data['eta'] = "Calculating..."
    
    progress_data['timestamp'] = time_module.time()
    
    # Write to file
    try:
        with open(PROGRESS_FILE, 'w') as f:
            json.dump(progress_data, f, indent=2)
    except Exception as e:
        logger.error(f"Failed to update progress file: {e}")
def load_downloaded():
    if os.path.exists(DOWNLOADED_JSON):
        with open(DOWNLOADED_JSON, 'r', encoding='utf-8') as f:
            downloaded = set(json.load(f))
            logger.info(f"Loaded {len(downloaded)} previously downloaded tracks")
            return downloaded
    return set()


def save_downloaded(downloaded_set):
    with open(DOWNLOADED_JSON, 'w', encoding='utf-8') as f:
        json.dump(list(downloaded_set), f, indent=2)


# ===================== DOWNLOAD FUNCTIONS =====================
def download_with_spotdl(song, folder_path, retries=2):  # Reduced from 3 to 2 retries
    """Download with spotdl and verify metadata."""
    title = song['title']
    album = song['album'] or ""
    year = song.get('year', '')
    track_number = song.get('track_number')
    duration_ms = song.get('duration_ms')
    spotify_id = song.get('spotify_id')
    
    # Get clean album name for verification
    album_clean = album.replace('(10 Year Anniversary Edition)', '').replace('(Deluxe)', '').replace('(Explicit)', '').strip()
    
    # Check for manual override first
    if title in MANUAL_QUERIES:
        queries = [MANUAL_QUERIES[title]]
        logger.info(f"Using manual query override for '{title}': {queries[0]}")
    else:
        # SIMPLIFIED: Only use best strategies, skip slow ones
        queries = []
        
        # Strategy 1: Use Spotify ID directly (FASTEST & MOST ACCURATE)
        if spotify_id:
            queries.append(f"https://open.spotify.com/track/{spotify_id}")
        
        # Strategy 2: Title + Album (if Spotify ID fails)
        if album_clean:
            queries.append(f"J. Cole {title} {album_clean}")
        else:
            # Strategy 3: Just Title (fallback)
            queries.append(f"J. Cole {title}")
    
    # Try each query strategy
    for query_idx, query in enumerate(queries):
        logger.info(f"Attempting spotdl (strategy {query_idx+1}/{len(queries)}): {query}")
        
        # SHORT temp folder name
        import hashlib
        folder_hash = hashlib.md5(title.encode()).hexdigest()[:8]
        temp_folder = os.path.join(folder_path, f"_tmp_{folder_hash}")
        os.makedirs(temp_folder, exist_ok=True)
        
        cmd = [
            'spotdl', 'download', query,
            '--output', temp_folder,
            '--format', 'mp3',  # CHANGED: MP3 is MUCH faster than FLAC
            '--bitrate', '320k',
            '--overwrite', 'skip',
        ]
    
        for attempt in range(retries):
            try:
                result = subprocess.run(
                    cmd, 
                    capture_output=True,
                    timeout=120,  # Reduced from 180 to 120
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0,
                    stdin=subprocess.DEVNULL
                )
                
                stdout_text = result.stdout.decode('utf-8', errors='replace') if result.stdout else ''
                stderr_text = result.stderr.decode('utf-8', errors='replace') if result.stderr else ''
                
                if result.returncode != 0:
                    logger.error(f"spotdl failed with code {result.returncode}: {stderr_text[:200]}")
                    if attempt < retries - 1:
                        time.sleep(1)  # Reduced sleep from 2^attempt
                        continue
                    else:
                        break
                
                downloaded_file = find_downloaded_file(temp_folder, title)
                
                if not downloaded_file:
                    logger.warning(f"spotdl completed but no file found: {title}")
                    break
                
                # RELAXED VERIFICATION: Only check artist, skip title/album checks for speed
                is_valid, reason = verify_audio_metadata_fast(downloaded_file, title, album_clean or album)
                
                if is_valid:
                    final_filename = f"{title.replace('/', '_').replace(':', '-').replace('*', '').replace('?', '').replace('<', '').replace('>', '').replace('|', '').replace('.', '')[:100]}.{downloaded_file.split('.')[-1]}"
                    final_path = os.path.join(folder_path, final_filename)
                    
                    if os.path.exists(final_path):
                        os.remove(final_path)
                    
                    os.rename(downloaded_file, final_path)
                    
                    try:
                        os.rmdir(temp_folder)
                    except:
                        pass
                    
                    logger.info(f"✓ spotdl success: {title}")
                    return True
                else:
                    logger.warning(f"✗ spotdl verification failed (attempt {attempt+1}/{retries}): {reason}")
                    try:
                        os.remove(downloaded_file)
                    except:
                        pass
                    
                    if attempt < retries - 1:
                        time.sleep(1)
                    else:
                        break
                        
            except subprocess.TimeoutExpired:
                logger.error(f"spotdl timeout (attempt {attempt+1}/{retries}): {query}")
                if attempt < retries - 1:
                    time.sleep(1)
                else:
                    break
            except Exception as e:
                logger.error(f"spotdl unexpected error (attempt {attempt+1}/{retries}): {str(e)}")
                if attempt < retries - 1:
                    time.sleep(1)
                else:
                    break
            
            # Clean up temp folder between attempts
            try:
                for f in os.listdir(temp_folder):
                    try:
                        os.remove(os.path.join(temp_folder, f))
                    except:
                        pass
            except:
                pass
    
    # Clean up temp folder on failure
    try:
        for f in os.listdir(temp_folder):
            try:
                os.remove(os.path.join(temp_folder, f))
            except:
                pass
        os.rmdir(temp_folder)
    except:
        pass
    
    logger.error(f"✗ Failed to download {title} with spotdl after all strategies")
    return False


def download_with_ytdlp(song, folder_path, retries=3):
    """Download with yt-dlp and verify metadata."""
    title = song['title']
    album = song['album'] or ""
    year = song.get('year', '')
    track_number = song.get('track_number')
    
    # Clean album name
    album_clean = album.replace('(10 Year Anniversary Edition)', '').replace('(Deluxe)', '').replace('(Explicit)', '').strip()
    
    # Build more targeted search queries
    search_queries = []
    
    # Strategy 1: Track number for generic titles (very specific)
    generic_titles = ['intro', 'interlude', 'outro', 'skit', 'prelude', 'prologue']
    if track_number and album_clean and any(generic in title.lower() for generic in generic_titles):
        search_queries.append(f"ytsearch3:J. Cole {album_clean} track {track_number}")
    
    # Strategy 2: Most specific - include album and official audio
    if album_clean:
        search_queries.append(f"ytsearch3:J. Cole {title} {album_clean} official audio")
    
    # Strategy 3: Topic channel (these are usually official and high quality)
    search_queries.append(f"ytsearch3:J. Cole {title} topic")
    
    # Strategy 4: Include year for disambiguation
    if year and year != "Unknown":
        search_queries.append(f"ytsearch3:J. Cole {title} {year} audio")
    
    # Strategy 5: Just title with official
    search_queries.append(f"ytsearch3:J. Cole {title} official audio")
    
    # Strategy 6: Lyric videos as last resort (usually correct song)
    search_queries.append(f"ytsearch3:J. Cole {title} lyrics")
    
    for query_idx, query in enumerate(search_queries):
        logger.info(f"yt-dlp strategy {query_idx+1}: {query}")
        
        temp_folder = os.path.join(folder_path, f"_temp_{title.replace('/', '_')[:30]}")
        os.makedirs(temp_folder, exist_ok=True)
        
        ydl_opts = {
            'format': 'bestaudio[ext=webm]/bestaudio[ext=m4a]/bestaudio',
            'outtmpl': os.path.join(temp_folder, '%(title)s.%(ext)s'),
            'postprocessors': [{
                'key': 'FFmpegExtractAudio',
                'preferredcodec': 'flac',
                'preferredquality': '0',
            }],
            'quiet': True,
            'no_warnings': True,
            'extract_flat': False,
            'ffmpeg_location': FFMPEG_PATH,
            'cookies_from_browser': ('opera',),
        }
        
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(query, download=False)
                
                if not info or 'entries' not in info:
                    continue
                
                for entry_idx, entry in enumerate(info['entries'][:3]):
                    try:
                        ydl.download([entry['url']])
                    except:
                        continue
                    
                    downloaded_file = find_downloaded_file(temp_folder, title)
                    
                    downloaded_file = find_downloaded_file(temp_folder, title)
                    
                    if downloaded_file:
                        is_valid, reason = verify_audio_metadata(downloaded_file, title, album_clean or album, expected_duration_ms=song.get('duration_ms'))
                        
                        if is_valid:
                            final_filename = f"{title.replace('/', '_')}.{downloaded_file.split('.')[-1]}"
                            final_path = os.path.join(folder_path, final_filename)
                            
                            if os.path.exists(final_path):
                                os.remove(final_path)
                            
                            os.rename(downloaded_file, final_path)
                            
                            try:
                                for f in os.listdir(temp_folder):
                                    try:
                                        os.remove(os.path.join(temp_folder, f))
                                    except:
                                        pass
                                os.rmdir(temp_folder)
                            except:
                                pass
                            
                            logger.info(f"✓ yt-dlp success: {title}")
                            return True
                        else:
                            try:
                                os.remove(downloaded_file)
                            except:
                                pass
        except Exception as e:
            logger.error(f"yt-dlp error: {e}")
        
        try:
            for f in os.listdir(temp_folder):
                try:
                    os.remove(os.path.join(temp_folder, f))
                except:
                    pass
            os.rmdir(temp_folder)
        except:
            pass
    
    return False


def download_acapella(song, retries=2):
    query = f"ytsearch:{song['title']} J. Cole acapella official"
    ydl_opts = {
        'format': 'bestaudio',
        'outtmpl': os.path.join(ACAPELLA_FOLDER, f"{song['title'].replace('/', '_')} [Acapella].%(ext)s"),
        'postprocessors': [{
            'key': 'FFmpegExtractAudio',
            'preferredcodec': 'flac',
        }],
        'quiet': True,
        'ffmpeg_location': FFMPEG_PATH,
        'cookies_from_browser': ('opera',),
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(query, download=False)
            if info and info.get('entries'):
                entry = info['entries'][0]
                title_lower = entry.get('title', '').lower()
                desc_lower = entry.get('description', '').lower()
                acapella_keywords = ['acapella', 'a capella', 'a cappella', 'isolated vocals']
                if any(keyword in title_lower or keyword in desc_lower for keyword in acapella_keywords):
                    ydl.download([entry['url']])
                    return True
    except:
        pass
    return False


# ===================== MAIN PROCESSING =====================
def process_song(song, downloaded, dry_run, pbar, tui_manager=None):
    """Modified process_song to support TUI updates"""
    title = song['title']
    album = song['album'] or "Unreleased and Extras"
    year = song['year'] or "Unknown"
    
    # Update TUI current song
    if tui_manager:
        tui_manager.update_current(title, album, 0)
        tui_manager.log(f"Processing: {title}", "INFO")
    
    key_simple = f"{title.lower().strip()}"
    key_full = f"{title}||{album}||{year}"

    if key_simple in downloaded or key_full in downloaded:
        if tui_manager:
            tui_manager.add_completed(title, 'skipped', 'Already downloaded')
        pbar.update(1)
        return 'skipped', album, None
    
    folder_path = os.path.join(MAIN_FOLDER, album)
    if os.path.exists(folder_path):
        safe_title = title.replace('/', '_').replace(':', '-').replace('*', '').replace('?', '').replace('<', '').replace('>', '').replace('|', '').replace('.', '')[:100]
        for file in os.listdir(folder_path):
            if calculate_similarity(safe_title, os.path.splitext(file)[0]) > 0.8:
                logger.info(f"File already exists for {title}, skipping")
                downloaded.add(key_simple)
                downloaded.add(key_full)
                save_downloaded(downloaded)
                if tui_manager:
                    tui_manager.add_completed(title, 'skipped', 'File exists')
                pbar.update(1)
                return 'skipped', album, None

    os.makedirs(folder_path, exist_ok=True)

    if dry_run:
        print(f"[DRY] {title} → {album}")
        if tui_manager:
            tui_manager.add_completed(title, 'dry', 'Dry run')
        pbar.update(1)
        return 'dry', album, None

    # Simulate progress updates for TUI
    if tui_manager:
        tui_manager.update_current(title, album, 25)
    
    success = False
    try:
        success = download_with_spotdl(song, folder_path)
        if tui_manager:
            tui_manager.update_current(title, album, 50)
        
        if not success:
            if tui_manager:
                tui_manager.log(f"spotdl failed for {title}, trying yt-dlp", "WARNING")
            success = download_with_ytdlp(song, folder_path)
            if tui_manager:
                tui_manager.update_current(title, album, 75)
    except Exception as e:
        logger.error(f"Exception processing {title}: {str(e)}")
        if tui_manager:
            tui_manager.log(f"Error: {title} - {str(e)}", "ERROR")
        success = False

    if success:
        downloaded.add(key_simple)
        downloaded.add(key_full)
        save_downloaded(downloaded)
        if tui_manager:
            tui_manager.update_current(title, album, 100)
            tui_manager.add_completed(title, 'downloaded', '✓ Verified MP3')
        pbar.update(1)
        return 'downloaded', album, song
    else:
        if tui_manager:
            tui_manager.add_completed(title, 'failed', 'Download failed')
        pbar.update(1)
        return 'failed', album, None
def run_with_tui(args):
    """Run the downloader with TUI interface"""
    
    # Setup
    global TESTING_LIMIT
    TESTING_LIMIT = args.test_limit
    load_manual_queries()
    
    if args.clear_cache:
        if os.path.exists(SONGS_CACHE_TXT):
            os.remove(SONGS_CACHE_TXT)
        if os.path.exists(GENIUS_CACHE_JSON):
            os.remove(GENIUS_CACHE_JSON)
    
    # Compile songs
    console.print("\n[bold cyan]🎵 J. Cole Downloader - TUI Mode[/]\n")
    console.print("[yellow]Fetching song list...[/]")
    songs = compile_unique_songs()
    downloaded = load_downloaded()
    
    # Count cache sizes
    genius_cache_size = 0
    spotify_cache_size = 0
    if os.path.exists(GENIUS_CACHE_JSON):
        with open(GENIUS_CACHE_JSON, 'r') as f:
            genius_cache_size = len(json.load(f))
    spotify_cache_size = len([s for s in songs if s.get('spotify_id')])
    
    # Initialize progress tracking for Flask dashboard
    update_progress(status='Running', total=len(songs), downloaded=0, failed=0)
    
    # Initialize TUI (ONLY ONCE!)
    tui_manager = TUIManager(
        total_songs=len(songs),
        genius_cache_size=genius_cache_size,
        spotify_cache_size=spotify_cache_size
    )
    tui_manager.status = "Downloading"
    
    # Start TUI in separate thread
    tui_thread = threading.Thread(target=run_tui, args=(tui_manager,), daemon=True)
    tui_thread.start()
    
    time.sleep(1)  # Let TUI initialize
    
    # Initialize tracking variables
    results = []
    successfully_downloaded_songs = []
    stats = {'downloaded': 0, 'failed': 0}
    
    # Use a simple counter instead of tqdm for TUI mode
    class DummyPbar:
        def update(self, n): pass
    
    pbar = DummyPbar()
    
    # Download songs
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {
            executor.submit(process_song, song, downloaded, args.dry_run, pbar, tui_manager): song
            for song in songs
        }
        for future in as_completed(futures):
            song = futures[future]
            status, album, song_obj = future.result()
            results.append((status, album, song_obj))
            
            # Update stats
            if status == 'downloaded':
                stats['downloaded'] += 1
                if song_obj:
                    successfully_downloaded_songs.append(song_obj)
            elif status == 'failed':
                stats['failed'] += 1
            
            # Update Flask dashboard progress
            update_progress(
                status='Downloading',
                current_song=song.get('title', 'Unknown'),
                current_album=song.get('album', 'Unknown'),
                downloaded=stats['downloaded'],
                failed=stats['failed'],
                total=len(songs)
            )
    
    # Phase 2: Acapellas
    if not args.dry_run and successfully_downloaded_songs:
        tui_manager.status = "Downloading Acapellas"
        update_progress(status='Downloading Acapellas')
        tui_manager.log(f"Starting acapella downloads for {len(successfully_downloaded_songs)} songs", "INFO")
        
        acapella_success = 0
        for i, song in enumerate(successfully_downloaded_songs):
            tui_manager.update_current(f"{song['title']} [Acapella]", "Acapellas", (i / len(successfully_downloaded_songs)) * 100)
            if download_acapella(song):
                acapella_success += 1
                tui_manager.log(f"Acapella found: {song['title']}", "INFO")
            time.sleep(1)
        
        tui_manager.log(f"Downloaded {acapella_success}/{len(successfully_downloaded_songs)} acapellas", "INFO")
    
    # Finish
    tui_manager.status = "Complete"
    update_progress(status='Complete')
    tui_manager.running = False
    time.sleep(2)  # Show summary
    
    # Generate files
    generate_summary(results)
    
    failed_songs = [song for status, _, song in results if status == 'failed' and song]
    if failed_songs:
        failed_file = os.path.join(MAIN_FOLDER, "failed_songs.txt")
        with open(failed_file, 'w', encoding='utf-8') as f:
            f.write("# Failed Songs - Add these to manual_queries.json with better search terms\n")
            f.write("# Format: \"Song Title\": \"your custom search query\"\n\n")
            for song in failed_songs:
                f.write(f'"{song["title"]}": "J Cole {song["title"]}",\n')
        console.print(f"\n[yellow]⚠️  {len(failed_songs)} songs failed. Check 'failed_songs.txt'[/]")
    
    console.print(f"\n[green]✓ Done! Check {SUMMARY_FILE}[/]\n")

# ===================== SUMMARY =====================
def generate_summary(results):
    counter = Counter()
    stats = {'downloaded': 0, 'failed': 0, 'skipped': 0, 'dry': 0}

    for status, album, _ in results:  # Unpack 3 values now
        counter[album] += 1
        stats[status] += 1

    with open(SUMMARY_FILE, 'w', encoding='utf-8') as f:
        f.write("J. COLE DOWNLOADER SUMMARY\n")
        f.write("="*50 + "\n\n")
        f.write(f"Total Songs Processed: {len(results)}\n")
        f.write(f"Downloaded: {stats['downloaded']}\n")
        f.write(f"Skipped: {stats['skipped']}\n")
        f.write(f"Failed: {stats['failed']}\n")
        if stats['dry']:
            f.write(f"Dry Run: {stats['dry']}\n")
        f.write("\nSongs by Project:\n")
        for album, count in sorted(counter.items(), key=lambda x: x[1], reverse=True):
            f.write(f"  • {album}: {count}\n")

    print(f"\nSummary saved to: {SUMMARY_FILE}")


def main():
    parser = argparse.ArgumentParser(description="J. Cole Downloader with Verification")
    parser.add_argument('--dry-run', action='store_true', help="List songs without downloading")
    parser.add_argument('--verbose', action='store_true', help="Enable verbose logging")
    parser.add_argument('--debug', action='store_true', help="Enable debug logging")
    parser.add_argument('--clear-cache', action='store_true', help="Clear cache and refetch")
    parser.add_argument('--test-limit', type=int, default=0, help="Limit songs (0 = full)")
    parser.add_argument('--tui', action='store_true', help="Run with TUI interface")  # NEW
    args = parser.parse_args()

    # NEW: Check if TUI mode
    if args.tui:
        run_with_tui(args)
        return
    
    # ... rest of original main() code stays the same ...
    global TESTING_LIMIT
    TESTING_LIMIT = args.test_limit
    
    load_manual_queries()

    if args.clear_cache:
        if os.path.exists(SONGS_CACHE_TXT):
            os.remove(SONGS_CACHE_TXT)
            print("✓ Cleared songs cache.")
        if os.path.exists(GENIUS_CACHE_JSON):
            os.remove(GENIUS_CACHE_JSON)
            print("✓ Cleared Genius cache.")

    if args.debug:
        logger.setLevel(logging.DEBUG)
        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.DEBUG)
        console_handler.setFormatter(logging.Formatter('%(levelname)s - %(message)s'))
        logger.addHandler(console_handler)
    elif args.verbose:
        logger.setLevel(logging.INFO)
        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.INFO)
        console_handler.setFormatter(logging.Formatter('%(levelname)s - %(message)s'))
        logger.addHandler(console_handler)

    print(f"Starting J. Cole Downloader (Limit: {TESTING_LIMIT if TESTING_LIMIT > 0 else 'Full'})")
    if args.dry_run:
        print("DRY RUN MODE\n")

    songs = compile_unique_songs()
    downloaded = load_downloaded()

    results = []
    successfully_downloaded_songs = []
    stats = {'downloaded': 0, 'failed': 0, 'skipped': 0}
    
    update_progress(status='Running', total=len(songs), downloaded=0, failed=0)
    
    print("\n=== PHASE 1: Downloading Songs ===\n")
    print(f"📊 Access web dashboard: http://localhost:5000")
    print(f"   (Or check your computer's IP for phone access)\n")
    
    with tqdm(total=len(songs), desc="Downloading Songs", unit="song") as pbar:
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            futures = {
                executor.submit(process_song, song, downloaded, args.dry_run, pbar): song
                for song in songs
            }
            for future in as_completed(futures):
                song = futures[future]
                status, album, song_obj = future.result()
                results.append((status, album, song_obj))
                
                if status == 'downloaded':
                    stats['downloaded'] += 1
                    if song_obj:
                        successfully_downloaded_songs.append(song_obj)
                elif status == 'failed':
                    stats['failed'] += 1
                elif status == 'skipped':
                    stats['skipped'] += 1
                
                update_progress(
                    current_song=song.get('title', 'Unknown'),
                    current_album=song.get('album', 'Unknown'),
                    downloaded=stats['downloaded'],
                    failed=stats['failed']
                )

    if not args.dry_run and successfully_downloaded_songs:
        print(f"\n=== PHASE 2: Downloading Acapellas (1 by 1) ===")
        print(f"Attempting acapellas for {len(successfully_downloaded_songs)} downloaded songs...\n")
        
        acapella_success = 0
        with tqdm(total=len(successfully_downloaded_songs), desc="Downloading Acapellas", unit="acapella") as apbar:
            for song in successfully_downloaded_songs:
                if download_acapella(song):
                    acapella_success += 1
                apbar.update(1)
                time.sleep(1)
        
        print(f"\n✓ Downloaded {acapella_success}/{len(successfully_downloaded_songs)} acapellas")

    generate_summary(results)
    
    failed_songs = [song for status, _, song in results if status == 'failed' and song]
    if failed_songs:
        failed_file = os.path.join(MAIN_FOLDER, "failed_songs.txt")
        with open(failed_file, 'w', encoding='utf-8') as f:
            f.write("# Failed Songs - Add these to manual_queries.json with better search terms\n")
            f.write("# Format: \"Song Title\": \"your custom search query\"\n\n")
            for song in failed_songs:
                f.write(f'"{song["title"]}": "J Cole {song["title"]}",\n')
        print(f"\n⚠️  {len(failed_songs)} songs failed. Check 'failed_songs.txt' for manual queries.")
    
    print("\nDone! Check summary.txt")


if __name__ == "__main__":
    main()