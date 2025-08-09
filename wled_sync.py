import json
import socket
import struct
import subprocess
import threading
import time
import select
import numpy as np
from scipy.fft import fft
from scipy.signal import find_peaks
import requests
import websocket

class WLedSync:
    def __init__(self):
        self.config = self.load_config()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, b'\x01')
        self.target = (self.config['wled_multicast_ip'], self.config['wled_port'])
        self.ha_url = "http://supervisor/core"
        self.ha_token = self.get_ha_token()
        self.ws = None
        self.is_playing = False
        self.squeeze_proc = None
        self.sample_rate = 44100  # Default, will parse
        self.channels = 2  # Default stereo
        self.bytes_per_sample = 2  # S16_LE
        self.processing_thread = None

    def load_config(self):
        with open('/data/options.json') as f:
            return json.load(f)

    def get_ha_token(self):
        return open('/run/supervisor_token').read().strip()

    def start_squeezelite(self):
        args = [
            "squeezelite",
            "-s", f"{self.config['ma_server_ip']}:{self.config['ma_server_port']}",
            "-n", self.config['player_name'],
            "-o", "-",  # Output to stdout
            "-d", "all=info"  # Log level to parse format
        ]
        self.squeeze_proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        threading.Thread(target=self.parse_stderr).start()

    def parse_stderr(self):
        while True:
            line = self.squeeze_proc.stderr.readline().decode().strip()
            if not line:
                break
            if "rate:" in line:
                # Parse e.g., "output_thread: format: S16_LE channels: 2 rate: 44100"
                parts = line.split()
                for i, p in enumerate(parts):
                    if p == "rate:":
                        self.sample_rate = int(parts[i+1])
                    elif p == "channels:":
                        self.channels = int(parts[i+1])
                print(f"Parsed: rate={self.sample_rate}, channels={self.channels}")

    def process_audio(self):
        chunk_bytes = self.config['chunk_size'] * self.channels * self.bytes_per_sample
        while self.is_playing:
            ready = select.select([self.squeeze_proc.stdout], [], [], 1.0)
            if ready[0]:
                data = self.squeeze_proc.stdout.read(chunk_bytes)
                if len(data) < chunk_bytes:
                    continue
                audio = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
                if self.channels > 1:
                    audio = np.mean(audio.reshape(-1, self.channels), axis=1)
                sample_raw = np.mean(np.abs(audio)) * 32767
                sample_smth = sample_raw  # Add smoothing/AGC if needed
                fft_data = np.abs(fft(audio))[:len(audio)//2]
                peaks, _ = find_peaks(fft_data, height=0)
                sample_peak = 1 if len(peaks) > 0 else 0
                reserved = 0
                freq_bins = np.logspace(0, np.log10(len(fft_data)), self.config['fft_bins'] + 1).astype(int)
                fft_result = [int(np.mean(fft_data[freq_bins[i]:freq_bins[i+1]]) / 256) for i in range(self.config['fft_bins'])]
                fft_magnitude = float(np.max(fft_data)) if len(fft_data) > 0 else 0.0
                fft_major_peak = float(np.argmax(fft_data) * (self.sample_rate / 2) / len(fft_data)) if len(fft_data) > 0 else 0.0

                header = b'\x00\x00\x02\x00'  # WARLS V2 (assuming protocol)
                packet = header + struct.pack('<ffBB' + 'B'*self.config['fft_bins'] + 'ff', sample_raw, sample_smth, sample_peak, reserved, *fft_result, fft_magnitude, fft_major_peak)
                self.sock.sendto(packet, self.target)

    def check_playback_state(self):
        headers = {"Authorization": f"Bearer {self.ha_token}", "Content-Type": "application/json"}
        try:
            resp = requests.get(f"{self.ha_url}/api/states/{self.config['ma_entity_id']}", headers=headers)
            state = resp.json()['state']
            return state == 'playing'
        except:
            return False

    def on_ws_message(self, ws, message):
        msg = json.loads(message)
        if msg['type'] == 'event' and msg['event']['data']['entity_id'] == self.config['ma_entity_id']:
            new_state = msg['event']['data']['new_state']['state']
            self.is_playing = new_state == 'playing'
            if self.is_playing and not self.processing_thread:
                self.processing_thread = threading.Thread(target=self.process_audio)
                self.processing_thread.start()
            elif not self.is_playing and self.processing_thread:
                # Wait for thread to stop on no data
                pass

    def setup_ws(self):
        ws_url = f"ws://supervisor/core/websocket"
        self.ws = websocket.WebSocketApp(ws_url,
                                         on_message=self.on_ws_message,
                                         header={"Authorization": f"Bearer {self.ha_token}"})
        self.ws.on_open = self.on_ws_open
        threading.Thread(target=self.ws.run_forever).start()

    def on_ws_open(self, ws):
        sub_id = 1
        ws.send(json.dumps({
            "id": sub_id,
            "type": "subscribe_events",
            "event_type": "state_changed",
            "entity_id": self.config['ma_entity_id']
        }))
        self.is_playing = self.check_playback_state()
        if self.is_playing:
            self.processing_thread = threading.Thread(target=self.process_audio)
            self.processing_thread.start()

    def run(self):
        self.start_squeezelite()
        self.setup_ws()
        while True:
            if self.squeeze_proc.poll() is not None:
                break
            time.sleep(1)
        print("Squeezelite exited")

if __name__ == "__main__":
    sync = WLedSync()
    sync.run()