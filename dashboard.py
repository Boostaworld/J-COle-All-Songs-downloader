"""
Flask Web Dashboard for J. Cole Downloader
Run this alongside the main downloader to monitor progress from anywhere.

Usage:
    python dashboard.py

Then visit: http://your-computer-ip:5000 from your phone
"""

from flask import Flask, render_template_string, jsonify
import json
import os
from datetime import datetime

app = Flask(__name__)

# Path to progress file (same as main script)
PROGRESS_FILE = r"C:\Users\kayla\OneDrive\Desktop\J Cole\Songs\download_progress.json"

HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>J. Cole Downloader Progress</title>
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Arial, sans-serif;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            min-height: 100vh;
            padding: 20px;
            color: white;
        }
        .container {
            max-width: 800px;
            margin: 0 auto;
        }
        .card {
            background: rgba(255, 255, 255, 0.1);
            backdrop-filter: blur(10px);
            border-radius: 20px;
            padding: 30px;
            margin-bottom: 20px;
            box-shadow: 0 8px 32px rgba(0, 0, 0, 0.1);
        }
        h1 {
            font-size: 2.5em;
            margin-bottom: 10px;
            text-shadow: 2px 2px 4px rgba(0,0,0,0.2);
        }
        .subtitle {
            opacity: 0.9;
            margin-bottom: 30px;
        }
        .progress-container {
            background: rgba(0, 0, 0, 0.2);
            border-radius: 10px;
            height: 40px;
            overflow: hidden;
            margin: 20px 0;
        }
        .progress-bar {
            background: linear-gradient(90deg, #4CAF50, #8BC34A);
            height: 100%;
            transition: width 0.5s ease;
            display: flex;
            align-items: center;
            justify-content: center;
            font-weight: bold;
        }
        .stats {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
            gap: 15px;
            margin: 20px 0;
        }
        .stat {
            background: rgba(255, 255, 255, 0.1);
            padding: 15px;
            border-radius: 10px;
            text-align: center;
        }
        .stat-value {
            font-size: 2em;
            font-weight: bold;
            display: block;
            margin-bottom: 5px;
        }
        .stat-label {
            opacity: 0.8;
            font-size: 0.9em;
        }
        .current-song {
            background: rgba(76, 175, 80, 0.2);
            padding: 20px;
            border-radius: 10px;
            margin: 20px 0;
        }
        .song-title {
            font-size: 1.3em;
            font-weight: bold;
            margin-bottom: 5px;
        }
        .song-album {
            opacity: 0.8;
        }
        .status {
            display: inline-block;
            padding: 5px 15px;
            border-radius: 20px;
            font-size: 0.9em;
            font-weight: bold;
            margin-bottom: 10px;
        }
        .status.running { background: #4CAF50; }
        .status.paused { background: #FF9800; }
        .status.complete { background: #2196F3; }
        .eta {
            font-size: 1.1em;
            margin: 10px 0;
        }
        .refresh-note {
            text-align: center;
            opacity: 0.7;
            font-size: 0.9em;
            margin-top: 20px;
        }
        @keyframes pulse {
            0%, 100% { opacity: 1; }
            50% { opacity: 0.5; }
        }
        .loading {
            animation: pulse 2s infinite;
        }
    </style>
    <script>
        function updateProgress() {
            fetch('/api/progress')
                .then(response => response.json())
                .then(data => {
                    // Update progress bar
                    const progressBar = document.getElementById('progress-bar');
                    progressBar.style.width = data.progress + '%';
                    progressBar.textContent = data.progress.toFixed(1) + '%';
                    
                    // Update stats
                    document.getElementById('downloaded').textContent = data.downloaded;
                    document.getElementById('failed').textContent = data.failed;
                    document.getElementById('remaining').textContent = data.remaining;
                    document.getElementById('total').textContent = data.total;
                    
                    // Update current song
                    if (data.current_song) {
                        document.getElementById('current-song').innerHTML = 
                            '<div class="song-title">🎵 ' + data.current_song + '</div>' +
                            '<div class="song-album">' + data.current_album + '</div>';
                    }
                    
                    // Update status
                    const statusEl = document.getElementById('status');
                    statusEl.textContent = data.status;
                    statusEl.className = 'status ' + data.status.toLowerCase();
                    
                    // Update ETA
                    document.getElementById('eta').textContent = 'ETA: ' + data.eta;
                    
                    // Update last update time
                    document.getElementById('last-update').textContent = 
                        'Last updated: ' + new Date(data.timestamp * 1000).toLocaleTimeString();
                })
                .catch(err => console.error('Error fetching progress:', err));
        }
        
        // Update every 2 seconds
        setInterval(updateProgress, 2000);
        updateProgress(); // Initial load
    </script>
</head>
<body>
    <div class="container">
        <div class="card">
            <h1>🎤 J. Cole Downloader</h1>
            <div class="subtitle">Real-time download progress</div>
            
            <span id="status" class="status loading">Loading...</span>
            
            <div class="progress-container">
                <div id="progress-bar" class="progress-bar" style="width: 0%">0%</div>
            </div>
            
            <div class="stats">
                <div class="stat">
                    <span id="downloaded" class="stat-value">-</span>
                    <span class="stat-label">Downloaded</span>
                </div>
                <div class="stat">
                    <span id="failed" class="stat-value">-</span>
                    <span class="stat-label">Failed</span>
                </div>
                <div class="stat">
                    <span id="remaining" class="stat-value">-</span>
                    <span class="stat-label">Remaining</span>
                </div>
                <div class="stat">
                    <span id="total" class="stat-value">-</span>
                    <span class="stat-label">Total</span>
                </div>
            </div>
            
            <div id="current-song" class="current-song">
                <div class="song-title">Waiting to start...</div>
            </div>
            
            <div id="eta" class="eta">ETA: Calculating...</div>
            
            <div class="refresh-note" id="last-update">
                Updates every 2 seconds
            </div>
        </div>
    </div>
</body>
</html>
"""

@app.route('/')
def index():
    return render_template_string(HTML_TEMPLATE)

@app.route('/api/progress')
def get_progress():
    """API endpoint that returns current progress as JSON"""
    try:
        if os.path.exists(PROGRESS_FILE):
            with open(PROGRESS_FILE, 'r') as f:
                data = json.load(f)
                return jsonify(data)
        else:
            return jsonify({
                'status': 'Waiting',
                'progress': 0,
                'downloaded': 0,
                'failed': 0,
                'remaining': 0,
                'total': 0,
                'current_song': 'Not started yet',
                'current_album': '',
                'eta': 'Waiting to start',
                'timestamp': datetime.now().timestamp()
            })
    except Exception as e:
        return jsonify({
            'status': 'Error',
            'progress': 0,
            'downloaded': 0,
            'failed': 0,
            'remaining': 0,
            'total': 0,
            'current_song': f'Error: {str(e)}',
            'current_album': '',
            'eta': 'Unknown',
            'timestamp': datetime.now().timestamp()
        }), 500

if __name__ == '__main__':
    # Get local IP
    import socket
    hostname = socket.gethostname()
    local_ip = socket.gethostbyname(hostname)
    
    print("=" * 60)
    print("🎵 J. COLE DOWNLOADER DASHBOARD")
    print("=" * 60)
    print(f"\n📱 Access from your phone:")
    print(f"   http://{local_ip}:5000")
    print(f"\n💻 Access from this computer:")
    print(f"   http://localhost:5000")
    print("\n⚠️  Make sure your phone is on the same WiFi network!")
    print("=" * 60)
    print("\nStarting server...\n")
    
    # Run on all interfaces so it's accessible from other devices
    app.run(host='0.0.0.0', port=5000, debug=False)