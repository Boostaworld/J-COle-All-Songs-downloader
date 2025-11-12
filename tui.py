"""
TUI Module for J. Cole Downloader
Uses Rich library for a professional terminal interface
"""

import threading
import time
from datetime import datetime, timedelta
from collections import deque
from rich.console import Console
from rich.live import Live
from rich.layout import Layout
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, BarColumn, TextColumn, TimeRemainingColumn
from rich.table import Table
from rich.text import Text
from rich import box
from rich.align import Align
import queue

console = Console()


class TUIManager:
    """Manages the TUI state and rendering"""
    
    def __init__(self, total_songs, genius_cache_size=0, spotify_cache_size=0):
        self.total_songs = total_songs
        self.downloaded = 0
        self.failed = 0
        self.skipped = 0
        self.current_song = ""
        self.current_album = ""
        self.current_progress = 0
        self.status = "Initializing"
        self.start_time = time.time()
        self.genius_cache_size = genius_cache_size
        self.spotify_cache_size = spotify_cache_size
        
        # Song history (last 10 songs)
        self.song_history = deque(maxlen=10)
        
        # Log messages (last 20)
        self.log_messages = deque(maxlen=20)
        
        # Control flags
        self.paused = False
        self.show_logs = False
        self.running = True
        
        # Thread-safe message queue
        self.message_queue = queue.Queue()
        
        # Speed tracking
        self.speed_samples = deque(maxlen=10)
        self.last_download_time = time.time()
        
    def update_current(self, song_title, album, progress=0):
        """Update currently downloading song"""
        self.current_song = song_title
        self.current_album = album
        self.current_progress = progress
        
    def add_completed(self, song_title, status, details=""):
        """Add a song to history"""
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.song_history.append({
            'title': song_title,
            'status': status,
            'details': details,
            'time': timestamp
        })
        
        if status == 'downloaded':
            self.downloaded += 1
            # Track download speed
            now = time.time()
            time_diff = now - self.last_download_time
            if time_diff > 0:
                self.speed_samples.append(1.0 / time_diff)  # songs per second
            self.last_download_time = now
        elif status == 'failed':
            self.failed += 1
        elif status == 'skipped':
            self.skipped += 1
            
    def log(self, message, level="INFO"):
        """Add a log message"""
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.log_messages.append(f"[{timestamp}] {level}: {message}")
        
    def get_eta(self):
        """Calculate ETA"""
        if self.downloaded == 0:
            return "Calculating..."
        
        elapsed = time.time() - self.start_time
        remaining = self.total_songs - (self.downloaded + self.failed + self.skipped)
        
        if remaining <= 0:
            return "Complete"
        
        avg_time = elapsed / self.downloaded
        eta_seconds = avg_time * remaining
        
        if eta_seconds < 60:
            return f"{int(eta_seconds)} s"
        elif eta_seconds < 3600:
            return f"{int(eta_seconds / 60)} m"
        else:
            hours = int(eta_seconds / 3600)
            minutes = int((eta_seconds % 3600) / 60)
            return f"{hours}h {minutes}m"
    
    def get_speed(self):
        """Get current download speed"""
        if not self.speed_samples:
            return "0.0 songs/s"
        
        avg_speed = sum(self.speed_samples) / len(self.speed_samples)
        if avg_speed < 0.1:
            return f"{avg_speed * 60:.1f} songs/min"
        return f"{avg_speed:.2f} songs/s"
    
    def get_runtime(self):
        """Get formatted runtime"""
        elapsed = int(time.time() - self.start_time)
        hours = elapsed // 3600
        minutes = (elapsed % 3600) // 60
        seconds = elapsed % 60
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    
    def generate_layout(self):
        """Generate the Rich layout"""
        layout = Layout()
        
        # Split into header, body, footer
        layout.split(
            Layout(name="header", size=7),
            Layout(name="body", ratio=1),
            Layout(name="footer", size=3)
        )
        
        # Header
        header_content = self._generate_header()
        layout["header"].update(header_content)
        
        # Body - split between current and history
        layout["body"].split_row(
            Layout(name="current", ratio=1),
            Layout(name="history", ratio=1)
        )
        
        current_panel = self._generate_current_panel()
        layout["body"]["current"].update(current_panel)
        
        if self.show_logs:
            logs_panel = self._generate_logs_panel()
            layout["body"]["history"].update(logs_panel)
        else:
            history_panel = self._generate_history_panel()
            layout["body"]["history"].update(history_panel)
        
        # Footer
        footer_content = self._generate_footer()
        layout["footer"].update(footer_content)
        
        return layout
    
    def _generate_header(self):
        """Generate header panel"""
        session_date = datetime.now().strftime("%Y-%m-%d")
        
        # Progress percentage
        total_processed = self.downloaded + self.failed + self.skipped
        progress_pct = (total_processed / self.total_songs * 100) if self.total_songs > 0 else 0
        
        # Status icon
        status_icon = "⏸️" if self.paused else "▶️" if self.status == "Downloading" else "🔄"
        
        title = Text.assemble(
            ("      🎵  J. COLE MUSIC DOWNLOADER", "bold cyan"),
            ("  —  Session: ", "dim"),
            (session_date, "bold yellow")
        )
        
        stats = Table.grid(padding=(0, 2))
        stats.add_column(justify="left")
        stats.add_column(justify="center")
        stats.add_column(justify="right")
        
        stats.add_row(
            f"Status: [bold cyan]{status_icon} {self.status}[/]  ▸  [green]{total_processed}[/] / [yellow]{self.total_songs}[/] Complete",
            f"Speed: [magenta]{self.get_speed()}[/]  |  ETA: [yellow]{self.get_eta()}[/]",
            f"Runtime: [cyan]{self.get_runtime()}[/]"
        )
        
        stats.add_row(
            f"✅ Downloaded: [green]{self.downloaded}[/]  ⚠️ Failed: [red]{self.failed}[/]  ⏭️ Skipped: [yellow]{self.skipped}[/]",
            "",
            f"Genius: [cyan]{self.genius_cache_size}[/] | Spotify: [cyan]{self.spotify_cache_size}[/]"
        )
        
        # Progress bar
        bar_width = 50
        filled = int(bar_width * progress_pct / 100)
        bar = "█" * filled + "░" * (bar_width - filled)
        progress_text = f"[cyan]{bar}[/] [bold yellow]{progress_pct:.1f}%[/]"
        
        stats.add_row(
            progress_text,
            "",
            ""
        )
        
        return Panel(
            Align.center(stats),
            title=title,
            border_style="cyan",
            box=box.DOUBLE
        )
    
    def _generate_current_panel(self):
        """Generate current download panel"""
        if not self.current_song:
            content = Text("Waiting for next song...", style="dim italic")
        else:
            # Progress bar for current song
            bar_width = 30
            filled = int(bar_width * self.current_progress / 100)
            bar = "█" * filled + "░" * (bar_width - filled)
            
            content = Table.grid(padding=(0, 1))
            content.add_column(justify="left")
            
            content.add_row(
                Text.assemble(
                    ("🎶  ", ""),
                    (self.current_song, "bold yellow"),
                    (f"  ({self.current_album})", "dim cyan")
                )
            )
            content.add_row("")
            content.add_row(
                Text.assemble(
                    ("Progress: ", "dim"),
                    (bar, "cyan"),
                    (f" {self.current_progress:.0f}%", "bold yellow")
                )
            )
            content.add_row(
                Text.assemble(
                    ("Status: ", "dim"),
                    (f"Downloading audio from YouTube | 320 kbps MP3", "green")
                )
            )
        
        return Panel(
            content,
            title="[bold cyan]Current Download[/]",
            border_style="green",
            padding=(1, 2)
        )
    
    def _generate_history_panel(self):
        """Generate song history panel"""
        table = Table(show_header=False, box=None, padding=(0, 1), expand=True)
        table.add_column("Status", width=3)
        table.add_column("Song", ratio=1)
        table.add_column("Details", width=20)
        
        if not self.song_history:
            table.add_row("", Text("No downloads yet...", style="dim italic"), "")
        else:
            for song in reversed(list(self.song_history)):
                if song['status'] == 'downloaded':
                    icon = "✅"
                    song_style = "green"
                elif song['status'] == 'failed':
                    icon = "⚠️"
                    song_style = "red"
                elif song['status'] == 'skipped':
                    icon = "⏭️"
                    song_style = "yellow"
                else:
                    icon = "⏳"
                    song_style = "cyan"
                
                title_text = Text(song['title'][:40], style=song_style)
                details_text = Text(song['details'], style="dim")
                
                table.add_row(icon, title_text, details_text)
        
        return Panel(
            table,
            title="[bold cyan]Recent Downloads[/]",
            border_style="blue",
            padding=(1, 1)
        )
    
    def _generate_logs_panel(self):
        """Generate logs panel"""
        table = Table(show_header=False, box=None, padding=(0, 1), expand=True)
        table.add_column("Log", ratio=1)
        
        if not self.log_messages:
            table.add_row(Text("No log messages...", style="dim italic"))
        else:
            for log in reversed(list(self.log_messages)):
                # Color code by level
                if "ERROR" in log:
                    style = "red"
                elif "WARNING" in log:
                    style = "yellow"
                else:
                    style = "dim"
                table.add_row(Text(log, style=style))
        
        return Panel(
            table,
            title="[bold cyan]Log Messages[/]",
            border_style="magenta",
            padding=(1, 1)
        )
    
    def _generate_footer(self):
        """Generate footer with controls"""
        controls = Text.assemble(
            ("  [", "dim"),
            ("P", "bold cyan"),
            ("]ause  [", "dim"),
            ("R", "bold cyan"),
            ("]etry Failed  [", "dim"),
            ("L", "bold cyan"),
            ("]ogs  [", "dim"),
            ("Q", "bold cyan"),
            ("]uit  ", "dim"),
        )
        
        return Panel(
            Align.center(controls),
            border_style="dim",
            box=box.ROUNDED
        )
    
    def generate_summary(self):
        """Generate final summary screen"""
        table = Table(title="📊 DOWNLOAD SUMMARY", box=box.DOUBLE, border_style="cyan")
        table.add_column("Metric", style="bold yellow", justify="right")
        table.add_column("Value", style="bold green")
        
        table.add_row("Total Songs", str(self.total_songs))
        table.add_row("Downloaded", f"[green]{self.downloaded}[/]")
        table.add_row("Failed", f"[red]{self.failed}[/]")
        table.add_row("Skipped", f"[yellow]{self.skipped}[/]")
        table.add_row("Runtime", self.get_runtime())
        table.add_row("Cache Saved", "genius_cache.json + downloaded_tracks.json")
        
        return Panel(
            Align.center(table),
            border_style="cyan",
            box=box.DOUBLE,
            padding=(2, 4)
        )


def run_tui(tui_manager):
    """Run the TUI in live mode"""
    with Live(tui_manager.generate_layout(), refresh_per_second=4, screen=True) as live:
        while tui_manager.running:
            live.update(tui_manager.generate_layout())
            time.sleep(0.25)
    
    # Show summary
    console.print("\n")
    console.print(tui_manager.generate_summary())
    console.print("\n")