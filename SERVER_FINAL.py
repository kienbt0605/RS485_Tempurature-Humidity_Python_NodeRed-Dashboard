import socket
import json
import threading
from datetime import datetime
import sys
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
import time
import paho.mqtt.client as mqtt

# Server config
HOST = '192.168.137.1'
PORT = 65432

# MQTT config
MQTT_BROKER = '127.0.0.1'
MQTT_PORT = 1883
MQTT_BASE_TOPIC = 'sensors/dual'
MQTT_QOS = 1
MQTT_USERNAME = None
MQTT_PASSWORD = None

# Register constants
REG_ADDR = 0x07D0
REG_BAUD = 0x07D1
UPDATE_CONFIG = "update_config"

# Baudrate mapping
BAUDRATE_MAP = {
    0: 4800,
    1: 9600,
    2: 19200,
    3: 38400
}

BAUDRATE_REVERSE = {v: k for k, v in BAUDRATE_MAP.items()}

class ServerGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("Server Monitor - Dual Sensor")
        self.root.geometry("1200x750")
        
        self.server_running = False
        self.server_thread = None
        self.server_socket = None

        # MQTT client placeholder
        self.mqtt_client = None

        self.sensor_cache = {
            1: {
                "data": None, 
                "conn": None, 
                "last_update": None,
                "slave_id": None,
                "baudrate": None
            },
            2: {
                "data": None, 
                "conn": None, 
                "last_update": None,
                "slave_id": None,
                "baudrate": None
            }
        }

        # monitor thread
        self.sensor_monitor_thread = None
        self.monitor_running = False

        self.setup_gui()

    def setup_gui(self):
        # control
        control_frame = ttk.LabelFrame(self.root, text="Điều khiển Server", padding=8)
        control_frame.pack(fill=tk.X, padx=5, pady=5)

        self.start_btn = ttk.Button(control_frame, text="Start Server", command=self.toggle_server)
        self.start_btn.pack(side=tk.LEFT, padx=5)

        self.status_label = ttk.Label(control_frame, text="Server: Stopped", foreground="red")
        self.status_label.pack(side=tk.LEFT, padx=10)

        # sensors display with configuration
        sensors_frame = ttk.LabelFrame(self.root, text="Dữ liệu Cảm biến (Liên tục)", padding=8)
        sensors_frame.pack(fill=tk.X, padx=5, pady=5)

        self.sensor_displays = {}
        for i in [1, 2]:
            frame = ttk.Frame(sensors_frame)
            frame.pack(fill=tk.X, pady=8, padx=10)

            # Sensor label
            ttk.Label(frame, text=f"Sensor {i}:", font=('Segoe UI', 10, 'bold')).pack(side=tk.LEFT, padx=6)
            
            # Connection status
            status_lbl = ttk.Label(frame, text="❌ Chưa kết nối", foreground="red")
            status_lbl.pack(side=tk.LEFT, padx=8)
            
            # Humidity
            humid_lbl = ttk.Label(frame, text="Độ ẩm: ---%", foreground="blue")
            humid_lbl.pack(side=tk.LEFT, padx=12)
            
            # Temperature
            temp_lbl = ttk.Label(frame, text="Nhiệt độ: ---°C", foreground="blue")
            temp_lbl.pack(side=tk.LEFT, padx=12)
            
            # Timestamp
            time_lbl = ttk.Label(frame, text="Cập nhật: ---", foreground="gray")
            time_lbl.pack(side=tk.LEFT, padx=12)
            
            # Separator
            ttk.Separator(frame, orient=tk.VERTICAL).pack(side=tk.LEFT, padx=10, fill=tk.Y)
            
            # Configuration info
            config_lbl = ttk.Label(frame, text="Cấu hình:", font=('Segoe UI', 9, 'bold'))
            config_lbl.pack(side=tk.LEFT, padx=6)
            
            slave_id_lbl = ttk.Label(frame, text="Slave ID: ---", foreground="purple")
            slave_id_lbl.pack(side=tk.LEFT, padx=8)
            
            baud_lbl = ttk.Label(frame, text="Baudrate: --- bps", foreground="purple")
            baud_lbl.pack(side=tk.LEFT, padx=8)

            self.sensor_displays[i] = {
                'status': status_lbl,
                'humid': humid_lbl,
                'temp': temp_lbl,
                'timestamp': time_lbl,
                'slave_id': slave_id_lbl,
                'baudrate': baud_lbl
            }

        # write slave id
        write_frame = ttk.LabelFrame(self.root, text="Ghi Thanh ghi 0x07D0 - Slave ID", padding=8)
        write_frame.pack(fill=tk.X, padx=5, pady=5)

        ttk.Label(write_frame, text="Sensor ID:").grid(row=0, column=0, padx=4)
        self.sensor_id = ttk.Entry(write_frame, width=6); self.sensor_id.insert(0, "1"); self.sensor_id.grid(row=0, column=1, padx=4)
        ttk.Label(write_frame, text="Slave ID mới:").grid(row=0, column=2, padx=4)
        self.new_slave_id = ttk.Entry(write_frame, width=6); self.new_slave_id.insert(0, "10"); self.new_slave_id.grid(row=0, column=3, padx=4)
        ttk.Button(write_frame, text="Ghi Slave ID", command=self.write_slave_id).grid(row=0, column=4, padx=6)
        self.write_status = ttk.Label(write_frame, text="", foreground="blue"); self.write_status.grid(row=0, column=5, padx=6)

        # baudrate
        baud_frame = ttk.LabelFrame(self.root, text="Ghi Thanh ghi 0x07D1 - Baudrate", padding=8)
        baud_frame.pack(fill=tk.X, padx=5, pady=5)
        ttk.Label(baud_frame, text="Sensor ID:").grid(row=0, column=0, padx=4)
        self.baud_sensor_id = ttk.Entry(baud_frame, width=6); self.baud_sensor_id.insert(0, "1"); self.baud_sensor_id.grid(row=0, column=1, padx=4)
        ttk.Label(baud_frame, text="Baudrate mới:").grid(row=0, column=2, padx=4)
        self.new_baudrate = ttk.Combobox(baud_frame, values=["4800","9600","19200","38400"], width=8, state="readonly")
        self.new_baudrate.set("9600"); self.new_baudrate.grid(row=0, column=3, padx=4)
        ttk.Button(baud_frame, text="Ghi Baudrate", command=self.write_baudrate).grid(row=0, column=4, padx=6)
        self.baud_status = ttk.Label(baud_frame, text="", foreground="blue"); self.baud_status.grid(row=0, column=5, padx=6)

        # update config
        update_frame = ttk.LabelFrame(self.root, text="Cập nhật cấu hình", padding=8)
        update_frame.pack(fill=tk.X, padx=5, pady=5)
        ttk.Label(update_frame, text="Sensor ID:").grid(row=0, column=0, padx=4)
        self.update_sensor_id = ttk.Entry(update_frame, width=6); self.update_sensor_id.insert(0, "1"); self.update_sensor_id.grid(row=0, column=1, padx=4)
        self.update_btn = ttk.Button(update_frame, text="Cập nhật", command=self.request_config_update)
        self.update_btn.grid(row=0, column=2, padx=6)
        self.update_status = ttk.Label(update_frame, text="Sẵn sàng", foreground="green"); self.update_status.grid(row=0, column=3, padx=6)

        # console log
        log_frame = ttk.LabelFrame(self.root, text="Console Log", padding=8)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        self.log_text = scrolledtext.ScrolledText(log_frame, height=12, font=('Courier New', 9))
        self.log_text.pack(fill=tk.BOTH, expand=True)

    def log(self, message, level="INFO"):
        timestamp = datetime.now().strftime('%H:%M:%S')
        if level == "INFO":
            prefix = "[INFO]"
            tag = "info"
        elif level == "SUCCESS":
            prefix = "[✅]"
            tag = "success"
        elif level == "ERROR":
            prefix = "[❌]"
            tag = "error"
        elif level == "WARNING":
            prefix = "[⚠️]"
            tag = "warning"
        else:
            prefix = "[*]"
            tag = "info"

        if not self.log_text.tag_names():
            self.log_text.tag_config("success", foreground="green")
            self.log_text.tag_config("error", foreground="red")
            self.log_text.tag_config("warning", foreground="orange")
            self.log_text.tag_config("info", foreground="black")

        self.log_text.insert(tk.END, f"{timestamp} {prefix} {message}\n", tag)
        self.log_text.see(tk.END)

    # MQTT methods
    def setup_mqtt(self):
        try:
            self.mqtt_client = mqtt.Client()
            if MQTT_USERNAME:
                self.mqtt_client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)

            def on_connect(client, userdata, flags, rc):
                if rc == 0:
                    self.log(f"MQTT connected to {MQTT_BROKER}:{MQTT_PORT}", "SUCCESS")
                else:
                    self.log(f"MQTT connect failed code {rc}", "ERROR")

            def on_disconnect(client, userdata, rc):
                self.log("MQTT disconnected", "INFO")

            self.mqtt_client.on_connect = on_connect
            self.mqtt_client.on_disconnect = on_disconnect
            self.mqtt_client.connect(MQTT_BROKER, MQTT_PORT, keepalive=60)
            self.mqtt_client.loop_start()
        except Exception as e:
            self.log(f"Lỗi khởi tạo MQTT: {e}", "ERROR")
            self.mqtt_client = None

    def mqtt_publish_sensor(self, sensor_id, payload, retain=False):
        if not self.mqtt_client:
            return
        topic_base = f"{MQTT_BASE_TOPIC}/sensor/{sensor_id}"
        try:
            self.mqtt_client.publish(topic_base, json.dumps(payload), qos=MQTT_QOS, retain=retain)
            if "temperature" in payload:
                self.mqtt_client.publish(f"{topic_base}/temperature", str(payload["temperature"]), qos=MQTT_QOS, retain=retain)
            if "humidity" in payload:
                self.mqtt_client.publish(f"{topic_base}/humidity", str(payload["humidity"]), qos=MQTT_QOS, retain=retain)
            # status topic
            self.mqtt_client.publish(f"{topic_base}/status", "ONLINE", qos=MQTT_QOS, retain=True)
            self.log(f"MQTT publish sensor {sensor_id}", "INFO")
        except Exception as e:
            self.log(f"Lỗi publish sensor {sensor_id}: {e}", "ERROR")

    def mqtt_publish_sensor_offline(self, sensor_id):
        if not self.mqtt_client:
            return
        topic_base = f"{MQTT_BASE_TOPIC}/sensor/{sensor_id}"
        payload = {
            "sensor_id": sensor_id,
            "status": "OFFLINE",
            "message": "Không có dữ liệu từ cảm biến",
            "timestamp": datetime.now().isoformat()
        }
        try:
            self.mqtt_client.publish(topic_base, json.dumps(payload), qos=MQTT_QOS, retain=True)
            self.mqtt_client.publish(f"{topic_base}/status", "OFFLINE", qos=MQTT_QOS, retain=True)
            self.log(f"MQTT publish OFFLINE sensor {sensor_id}", "WARNING")
        except Exception as e:
            self.log(f"Lỗi publish offline {sensor_id}: {e}", "ERROR")

    def mqtt_publish_no_sensor(self):
        if not self.mqtt_client:
            return
        payload = {
            "status": "NO_SENSORS",
            "message": "Không có cảm biến nào kết nối",
            "sensors": {k: "OFFLINE" for k in self.sensor_cache.keys()},
            "timestamp": datetime.now().isoformat()
        }
        try:
            self.mqtt_client.publish(f"{MQTT_BASE_TOPIC}/status", json.dumps(payload), qos=MQTT_QOS, retain=True)
            self.mqtt_client.publish(f"{MQTT_BASE_TOPIC}/alert", "Không có cảm biến nào kết nối", qos=MQTT_QOS, retain=True)
            self.log("MQTT publish NO_SENSORS alert", "WARNING")
        except Exception as e:
            self.log(f"Lỗi publish no_sensor: {e}", "ERROR")

    def start_sensor_monitor(self):
        self.monitor_running = True
        self.sensor_monitor_thread = threading.Thread(target=self._sensor_monitor_loop, daemon=True)
        self.sensor_monitor_thread.start()

    def _sensor_monitor_loop(self):
        timeout_seconds = 30
        check_interval = 5
        while self.monitor_running:
            try:
                now = datetime.now()
                any_online = False
                for sid in self.sensor_cache:
                    last = self.sensor_cache[sid]["last_update"]
                    if last and (now - last).total_seconds() < timeout_seconds:
                        any_online = True
                    else:
                        # if sensor had been online before and now timed out -> publish offline
                        if last and (now - last).total_seconds() >= timeout_seconds:
                            self.mqtt_publish_sensor_offline(sid)
                            # update GUI label via after to be safe
                            if sid in self.sensor_displays:
                                self.root.after(0, lambda s=sid: self.sensor_displays[s]['status'].config(text=f"⏱️ Hết thời gian (>{timeout_seconds}s)", foreground="red"))
                if not any_online:
                    self.mqtt_publish_no_sensor()
                time.sleep(check_interval)
            except Exception as e:
                self.log(f"Lỗi monitor: {e}", "ERROR")
                time.sleep(5)

    def write_slave_id(self):
        try:
            sensor_id = int(self.sensor_id.get())
            new_slave_id = int(self.new_slave_id.get())
            if sensor_id not in self.sensor_cache:
                self.write_status.config(text="ID không hợp lệ", foreground="red"); return
            conn = self.sensor_cache[sensor_id]["conn"]
            if not conn:
                self.write_status.config(text="Sensor chưa kết nối", foreground="red"); messagebox.showwarning("Cảnh báo", "Sensor chưa kết nối"); return
            cmd = {"command":"write_register","sensor_id":sensor_id,"register":0x07D0,"value":new_slave_id,"timestamp":datetime.now().isoformat()}
            conn.sendall(json.dumps(cmd).encode())
            self.write_status.config(text="Đã gửi", foreground="green")
            self.log(f"Gửi ghi Slave ID {new_slave_id} tới Sensor {sensor_id}", "SUCCESS")
        except Exception as e:
            self.write_status.config(text="Lỗi", foreground="red")
            self.log(f"Lỗi write_slave_id: {e}", "ERROR")

    def write_baudrate(self):
        try:
            sensor_id = int(self.baud_sensor_id.get())
            baudrate_value = int(self.new_baudrate.get())
            baud_code = BAUDRATE_REVERSE.get(baudrate_value)
            if baud_code is None:
                self.baud_status.config(text="Baudrate không hợp lệ", foreground="red"); return
            conn = self.sensor_cache[sensor_id]["conn"]
            if not conn:
                self.baud_status.config(text="Sensor chưa kết nối", foreground="red"); messagebox.showwarning("Cảnh báo", "Sensor chưa kết nối"); return
            cmd = {"command":"write_register","sensor_id":sensor_id,"register":0x07D1,"value":baud_code,"timestamp":datetime.now().isoformat()}
            conn.sendall(json.dumps(cmd).encode())
            self.baud_status.config(text="Đã gửi", foreground="green")
            self.log(f"Gửi ghi Baudrate code={baud_code} tới Sensor {sensor_id}", "SUCCESS")
        except Exception as e:
            self.log(f"Lỗi write_baudrate: {e}", "ERROR")
            self.baud_status.config(text="Lỗi", foreground="red")

    def request_config_update(self):
        try:
            sensor_id = int(self.update_sensor_id.get())
            conn = self.sensor_cache[sensor_id]["conn"]
            if not conn:
                self.update_status.config(text="Sensor chưa kết nối", foreground="red"); messagebox.showwarning("Cảnh báo", "Sensor chưa kết nối"); return
            cmd = {"command":UPDATE_CONFIG,"sensor_id":sensor_id,"timestamp":datetime.now().isoformat()}
            conn.sendall(json.dumps(cmd).encode())
            self.update_status.config(text="Đang gửi...", foreground="blue")
            self.log(f"Gửi lệnh cập nhật cấu hình tới Sensor {sensor_id}", "INFO")
        except Exception as e:
            self.log(f"Lỗi request_config_update: {e}", "ERROR")
            self.update_status.config(text="Lỗi", foreground="red")

    def toggle_server(self):
        if not self.server_running:
            self.start_server()
        else:
            self.stop_server()

    def start_server(self):
        try:
            # start mqtt
            self.setup_mqtt()

            # socket server
            self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.server_socket.bind((HOST, PORT))
            self.server_socket.listen(5)

            self.server_running = True
            self.server_thread = threading.Thread(target=self.server_loop, daemon=True)
            self.server_thread.start()

            # start monitor
            self.start_sensor_monitor()

            self.start_btn.config(text="Stop Server")
            self.status_label.config(text=f"Server: Running ({HOST}:{PORT})", foreground="green")
            self.log(f"Server started on {HOST}:{PORT}", "SUCCESS")

            # publish initial no-sensors (Node-RED debug will show)
            time.sleep(0.5)
            self.mqtt_publish_no_sensor()
        except Exception as e:
            self.log(f"Lỗi start_server: {e}", "ERROR")
            messagebox.showerror("Lỗi", f"Không thể khởi động server: {e}")

    def stop_server(self):
        self.server_running = False
        self.monitor_running = False
        if self.server_socket:
            try: self.server_socket.close()
            except: pass
        if self.mqtt_client:
            try:
                self.mqtt_client.loop_stop(); self.mqtt_client.disconnect()
            except: pass
        self.start_btn.config(text="Start Server")
        self.status_label.config(text="Server: Stopped", foreground="red")
        self.log("Server stopped", "INFO")

    def server_loop(self):
        while self.server_running:
            try:
                conn, addr = self.server_socket.accept()
                t = threading.Thread(target=self.handle_client, args=(conn, addr), daemon=True)
                t.start()
                self.log(f"New connection {addr[0]}:{addr[1]}", "INFO")
            except Exception:
                if self.server_running:
                    time.sleep(1)

    def handle_client(self, conn, addr):
        client_sensor_id = None
        buffer = b""
        try:
            while self.server_running:
                data = conn.recv(4096)
                if not data:
                    break
                buffer += data
                while True:
                    try:
                        payload = json.loads(buffer.decode())
                        buffer = b""
                        # sensor data
                        if "sensor_id" in payload and "humidity" in payload and "temperature" in payload:
                            sid = payload["sensor_id"]
                            client_sensor_id = sid
                            self.sensor_cache[sid]["conn"] = conn
                            self.sensor_cache[sid]["data"] = payload
                            self.sensor_cache[sid]["last_update"] = datetime.now()
                            # update GUI (use after to be thread-safe)
                            self.root.after(0, lambda s=sid, p=payload: self.update_sensor_display(s, p))
                            # publish mqtt
                            try:
                                self.mqtt_publish_sensor(sid, payload)
                            except Exception as me:
                                self.log(f"MQTT publish error: {me}", "WARNING")
                            # ack
                            resp = {"status":"OK","received_at":datetime.now().isoformat()}
                            conn.sendall(json.dumps(resp).encode())
                        # command responses - capture configuration info
                        elif "command_response" in payload:
                            self.log(f"Command response from {payload.get('sensor_id')}: {payload.get('command_response')}", "INFO")
                            # Extract and store configuration if present
                            sensor_id = payload.get('sensor_id')
                            if sensor_id and "slave_id" in payload:
                                self.sensor_cache[sensor_id]["slave_id"] = payload.get("slave_id")
                            if sensor_id and "baudrate" in payload:
                                self.sensor_cache[sensor_id]["baudrate"] = payload.get("baudrate")
                            # Update GUI display
                            if sensor_id:
                                self.root.after(0, lambda s=sensor_id: self.update_config_display(s))
                        else:
                            self.log(f"Unknown payload: {payload}", "WARNING")
                    except json.JSONDecodeError:
                        break
                    except Exception as e:
                        self.log(f"Error processing payload: {e}", "ERROR")
                        buffer = b""
                        break
        except Exception as e:
            self.log(f"Client error: {e}", "ERROR")
        finally:
            if client_sensor_id and client_sensor_id in self.sensor_cache:
                self.sensor_cache[client_sensor_id]["conn"] = None
                self.root.after(0, lambda s=client_sensor_id: self.sensor_displays[s]['status'].config(text="❌ Chưa kết nối", foreground="red"))
            try:
                conn.close()
            except:
                pass
            self.log(f"Client {addr[0]}:{addr[1]} disconnected", "INFO")

    def update_sensor_display(self, sensor_id, data):
        if sensor_id in self.sensor_displays:
            try:
                humidity = data.get('humidity', '---')
                temperature = data.get('temperature', '---')
                timestamp = data.get('timestamp', '')
                if timestamp:
                    try:
                        dt = datetime.fromisoformat(timestamp)
                        time_str = dt.strftime('%H:%M:%S')
                    except:
                        time_str = timestamp
                else:
                    time_str = datetime.now().strftime('%H:%M:%S')
                self.sensor_displays[sensor_id]['status'].config(text="✅ Đã kết nối", foreground="green")
                self.sensor_displays[sensor_id]['humid'].config(text=f"Độ ẩm: {humidity:.1f}%" if isinstance(humidity,(int,float)) else f"Độ ẩm: {humidity}%")
                self.sensor_displays[sensor_id]['temp'].config(text=f"Nhiệt độ: {temperature:.1f}°C" if isinstance(temperature,(int,float)) else f"Nhiệt độ: {temperature}°C")
                self.sensor_displays[sensor_id]['timestamp'].config(text=f"Cập nhật: {time_str}")
            except Exception as e:
                self.log(f"Update display error: {e}", "ERROR")

    def update_config_display(self, sensor_id):
        """Update sensor configuration display (Slave ID and Baudrate)"""
        if sensor_id in self.sensor_displays:
            try:
                slave_id = self.sensor_cache[sensor_id].get("slave_id")
                baudrate = self.sensor_cache[sensor_id].get("baudrate")
                
                # Update Slave ID display
                if slave_id is not None:
                    self.sensor_displays[sensor_id]['slave_id'].config(
                        text=f"Slave ID: {slave_id}",
                        foreground="purple"
                    )
                else:
                    self.sensor_displays[sensor_id]['slave_id'].config(
                        text="Slave ID: ---",
                        foreground="gray"
                    )
                
                # Update Baudrate display
                if baudrate is not None:
                    self.sensor_displays[sensor_id]['baudrate'].config(
                        text=f"Baudrate: {baudrate} bps",
                        foreground="purple"
                    )
                else:
                    self.sensor_displays[sensor_id]['baudrate'].config(
                        text="Baudrate: --- bps",
                        foreground="gray"
                    )
            except Exception as e:
                self.log(f"Update config display error: {e}", "ERROR")

def main():
    root = tk.Tk()
    app = ServerGUI(root)
    root.protocol("WM_DELETE_WINDOW", lambda: (app.stop_server(), root.destroy()))
    root.mainloop()

if __name__ == "__main__":
    main()