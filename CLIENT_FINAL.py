import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from collections import deque
import threading
import time
import struct
import serial
from datetime import datetime

# ====== CONSTANTS ======
TIMEOUT = 1.0               # Serial timeout (s)
READ_INTERVAL = 1.0         # Sensor poll period (s)
REG_READ_START = 0x0000
REG_READ_COUNT = 2          # humidity + temperature

# Mapping code → actual baudrate for config register
BAUD_CODE_TO_RATE = {
    1: 4800,
    2: 9600,
    3: 19200,
    4: 38400
}


# ====== SHARED SERIAL PORT (1 USB RS485 ↔ nhiều slave) ======
class SharedSerialPort:
    """
    Quản lý 1 cổng COM dùng chung cho nhiều cảm biến RS485 (multi-drop).
    Chỉ cho phép 1 request được gửi tại một thời điểm.
    """
    def __init__(self, com_port: str, baudrate: int):
        self.com_port = com_port
        self.baudrate = baudrate
        self.ser = None
        self.lock = threading.Lock()
        self.connected = False

    def connect(self) -> bool:
        """Mở cổng COM."""
        try:
            self.ser = serial.Serial(
                port=self.com_port,
                baudrate=self.baudrate,
                bytesize=8,
                parity=serial.PARITY_NONE,
                stopbits=1,
                timeout=TIMEOUT
            )
            self.connected = True
            print(f"[SharedPort] Connected {self.com_port} @ {self.baudrate} baud")
            return True

        except Exception as e:
            print(f"[SharedPort] Lỗi kết nối {self.com_port}: {e}")
            self.connected = False
            self.ser = None
            return False

    def disconnect(self):
        """Đóng cổng COM."""
        if self.ser:
            try:
                self.ser.close()
            except Exception:
                pass
        self.connected = False
        self.ser = None
        print("[SharedPort] Disconnected")

    def transceive(self, request_data: bytes, expected_min_len: int = 7, timeout_ms: int = 120):
        """
        Gửi 1 frame request và đọc response.
        Dùng lock để đảm bảo mỗi lần chỉ 1 sensor truy cập bus.
        """
        if not self.connected or not self.ser:
            return None

        with self.lock:
            try:
                # Clear buffer tránh dính dữ liệu cũ
                self.ser.reset_input_buffer()
                self.ser.reset_output_buffer()

                # Gửi request
                self.ser.write(request_data)

                # Đọc với timeout mềm
                start_time = time.time()
                response = b''
                while (time.time() - start_time) < (timeout_ms / 1000.0):
                    if self.ser.in_waiting > 0:
                        response += self.ser.read(self.ser.in_waiting)
                        if len(response) >= expected_min_len:
                            break
                    time.sleep(0.005)

                return response if response else None

            except Exception as e:
                print(f"[SharedPort] Lỗi truyền thông: {e}")
                return None


# ====== SENSOR PANEL (UI cho từng cảm biến) ======
class SensorPanel(ttk.LabelFrame):
    """Panel điều khiển / hiển thị cho 1 cảm biến slave."""
    def __init__(self, parent, sensor_id: int, shared_port: SharedSerialPort, app, **kwargs):
        super().__init__(parent, text=f"Sensor {sensor_id}", padding=10, **kwargs)
        self.sensor_id = sensor_id
        self.shared_port = shared_port
        self.app = app        # tham chiếu tới DualSensorClient để log

        self.running = False
        self.current_slave_id = sensor_id
        self.current_baudrate = 9600

        # Pending config (sau khi ghi thanh ghi cấu hình)
        self.pending_slave_id = self.current_slave_id
        self.pending_baudrate = self.current_baudrate

        # Lịch sử dữ liệu cho đồ thị (nhiệt độ & độ ẩm)
        self.temp_history = deque(maxlen=50)
        self.humi_history = deque(maxlen=50)
        self.sample_index = deque(maxlen=50)

        self.setup_gui()

    # ---------- GUI ----------
    def setup_gui(self):
        # Hàng cấu hình
        config_frame = ttk.Frame(self)
        config_frame.pack(fill=tk.X, pady=3)

        ttk.Label(config_frame, text="Slave ID:").grid(row=0, column=0, padx=4, sticky="e")
        self.slave_id_entry = ttk.Entry(config_frame, width=5)
        self.slave_id_entry.insert(0, str(self.current_slave_id))
        self.slave_id_entry.grid(row=0, column=1, padx=4)

        self.start_btn = ttk.Button(config_frame, text="Start", command=self.toggle_sensor)
        self.start_btn.grid(row=0, column=2, padx=4)

        self.status_lbl = ttk.Label(config_frame, text="Stopped", foreground="red")
        self.status_lbl.grid(row=0, column=3, padx=8)

        # Hàng ghi thanh ghi
        write_frame = ttk.Frame(self)
        write_frame.pack(fill=tk.X, pady=3)

        ttk.Label(write_frame, text="Register:").grid(row=0, column=0, padx=4, sticky="e")
        self.reg_entry = ttk.Entry(write_frame, width=10)
        self.reg_entry.insert(0, "0x07D0")
        self.reg_entry.grid(row=0, column=1, padx=4)

        ttk.Label(write_frame, text="Value:").grid(row=0, column=2, padx=4, sticky="e")
        self.value_entry = ttk.Entry(write_frame, width=10)
        self.value_entry.insert(0, "1")
        self.value_entry.grid(row=0, column=3, padx=4)

        self.write_btn = ttk.Button(write_frame, text="Write", command=self.write_register)
        self.write_btn.grid(row=0, column=4, padx=4)

        self.apply_btn = ttk.Button(write_frame, text="Apply Pending", command=self.update_configuration)
        self.apply_btn.grid(row=0, column=5, padx=4)

        # Hàng dữ liệu đo
        data_frame = ttk.Frame(self)
        data_frame.pack(fill=tk.X, pady=3)

        self.humi_var = tk.StringVar(value="---%")
        self.temp_var = tk.StringVar(value="---°C")

        ttk.Label(data_frame, text="Humidity:").grid(row=0, column=0, padx=4, sticky="e")
        ttk.Label(data_frame, textvariable=self.humi_var,
                  font=("Segoe UI", 11, "bold")).grid(row=0, column=1, padx=4)

        ttk.Label(data_frame, text="Temperature:").grid(row=0, column=2, padx=4, sticky="e")
        ttk.Label(data_frame, textvariable=self.temp_var,
                  font=("Segoe UI", 11, "bold")).grid(row=0, column=3, padx=4)

        ttk.Label(data_frame, text="Config:").grid(row=0, column=4, padx=4)
        self.config_status = ttk.Label(data_frame, text="Current", foreground="green")
        self.config_status.grid(row=0, column=5, padx=4)

        ttk.Label(data_frame, text="Pending:").grid(row=0, column=6, padx=4)
        self.pending_lbl = ttk.Label(
            data_frame,
            text=f"S:{self.pending_slave_id} B:{self.pending_baudrate}",
            foreground="blue"
        )
        self.pending_lbl.grid(row=0, column=7, padx=4)

        # Hàng TX/RX frame (hex dạng đơn giản)
        frame_row = ttk.LabelFrame(self, text="Modbus RTU Frames (hex)", padding=5)
        frame_row.pack(fill=tk.X, pady=4)

        ttk.Label(frame_row, text="TX:").grid(row=0, column=0, padx=4, sticky="e")
        self.tx_var = tk.StringVar(value="")
        ttk.Entry(frame_row, textvariable=self.tx_var, width=70,
                  state="readonly").grid(row=0, column=1, padx=4, pady=2)

        ttk.Label(frame_row, text="RX:").grid(row=1, column=0, padx=4, sticky="e")
        self.rx_var = tk.StringVar(value="")
        ttk.Entry(frame_row, textvariable=self.rx_var, width=70,
                  state="readonly").grid(row=1, column=1, padx=4, pady=2)

        # Khung đồ thị cho cảm biến này (2 chart: Temperature & Humidity)
        chart_frame = ttk.LabelFrame(self, text="Charts", padding=4)
        chart_frame.pack(fill=tk.BOTH, expand=False, pady=(2, 4))

        # Tạo Figure với 2 subplot: trên = nhiệt độ, dưới = độ ẩm
        self.fig = Figure(figsize=(4, 2.5), dpi=80)
        self.ax_temp = self.fig.add_subplot(211)
        self.ax_humi = self.fig.add_subplot(212, sharex=self.ax_temp)

        self.ax_temp.set_ylabel("Temp (°C)", fontsize=8)
        self.ax_humi.set_ylabel("Humi (%)", fontsize=8)
        self.ax_humi.set_xlabel("Sample", fontsize=8)

        self.ax_temp.grid(True, alpha=0.3)
        self.ax_humi.grid(True, alpha=0.3)

        # Khởi tạo line rỗng
        self.line_temp, = self.ax_temp.plot([], [], linewidth=1.0)
        self.line_humi, = self.ax_humi.plot([], [], linewidth=1.0)

        self.fig.tight_layout(pad=0.5)
        self.canvas = FigureCanvasTkAgg(self.fig, master=chart_frame)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

    # ---------- CONTROL ----------
    def toggle_sensor(self):
        if not self.running:
            self.start_sensor()
        else:
            self.stop_sensor()

    def start_sensor(self):
        if not self.shared_port or not self.shared_port.connected:
            messagebox.showwarning("Warning", f"Shared COM chưa kết nối.")
            self.status_lbl.config(text="No COM", foreground="red")
            return False

        try:
            self.current_slave_id = int(self.slave_id_entry.get())
        except ValueError:
            messagebox.showerror("Error", "Slave ID không hợp lệ")
            return False

        self.running = True
        self.start_btn.config(text="Stop")
        self.status_lbl.config(text="Active", foreground="green")
        self.config_status.config(text="Current", foreground="green")
        self.app.log(f"Sensor {self.sensor_id}: Start (Slave ID={self.current_slave_id})")
        return True

    def stop_sensor(self):
        self.running = False
        self.start_btn.config(text="Start")
        self.status_lbl.config(text="Stopped", foreground="red")
        self.app.log(f"Sensor {self.sensor_id}: Stopped")

    # ---------- CRC ----------
    def calculate_crc16(self, data: bytes) -> bytes:
        crc = 0xFFFF
        for b in data:
            crc ^= b
            for _ in range(8):
                if crc & 0x0001:
                    crc = (crc >> 1) ^ 0xA001
                else:
                    crc >>= 1

            return struct.pack('<H', crc)

    # ---------- CHART UPDATE ----------
    def update_chart(self, temperature: float, humidity: float):
        """Cập nhật dữ liệu đồ thị cho cảm biến hiện tại."""
        try:
            # Tăng index mẫu
            next_idx = self.sample_index[-1] + 1 if self.sample_index else 0
            self.sample_index.append(next_idx)
            self.temp_history.append(temperature)
            self.humi_history.append(humidity)

            x = list(self.sample_index)
            self.line_temp.set_data(x, list(self.temp_history))
            self.line_humi.set_data(x, list(self.humi_history))

            if x:
                xmin, xmax = x[0], x[-1] if len(x) > 1 else x[0] + 1
                self.ax_temp.set_xlim(xmin, xmax)
                self.ax_humi.set_xlim(xmin, xmax)

                # Autoscale theo dữ liệu
                self.ax_temp.relim()
                self.ax_temp.autoscale_view()
                self.ax_humi.relim()
                self.ax_humi.autoscale_view()

            self.canvas.draw_idle()
        except Exception as e:
            # Không để lỗi đồ thị làm hỏng luồng chính
            self.app.log(f"Sensor {self.sensor_id} chart error: {e}")

    # ---------- BUILD REQUEST ----------
    def build_read_request(self, slave: int, start: int, count: int) -> bytes:
        req = struct.pack('>BBHH', slave, 0x03, start, count)
        return req + self.calculate_crc16(req)

    def build_write_request(self, slave: int, reg: int, value: int) -> bytes:
        req = struct.pack('>BBHH', slave, 0x06, reg, value)
        return req + self.calculate_crc16(req)

    # ---------- READ SENSOR ----------
    def read_sensor(self):
        """Đọc 2 thanh ghi (humidity + temperature) từ slave."""
        if not self.running or not self.shared_port or not self.shared_port.connected:
            return None

        try:
            slave_id = int(self.slave_id_entry.get())
        except ValueError:
            self.status_lbl.config(text="Bad ID", foreground="red")
            return None

        # Build request
        req = self.build_read_request(slave_id, REG_READ_START, REG_READ_COUNT)

        # Hiển thị TX dưới dạng hex
        self.tx_var.set(' '.join(f"{b:02X}" for b in req))
        self.app.log(f"Sensor {self.sensor_id} → TX: {self.tx_var.get()}")

        # Gửi và nhận
        response = self.shared_port.transceive(
            req,
            expected_min_len=5 + 2 * REG_READ_COUNT,
            timeout_ms=150
        )

        # Không có trả lời
        if not response:
            self.rx_var.set("(no response)")
            self.status_lbl.config(text="No resp", foreground="orange")
            return None

        # Hiển thị RX hex
        self.rx_var.set(' '.join(f"{b:02X}" for b in response))
        self.app.log(f"Sensor {self.sensor_id} ← RX: {self.rx_var.get()}")

        # Phân tích frame
        if len(response) >= 7:
            try:
                humidity = ((response[3] << 8) | response[4]) / 10.0

                temp_raw = (response[5] << 8) | response[6]
                if temp_raw & 0x8000:   # Negative
                    temp_raw = -((~temp_raw & 0xFFFF) + 1)

                temperature = temp_raw / 10.0

                # Cập nhật UI
                self.humi_var.set(f"{humidity:.1f}%")
                self.temp_var.set(f"{temperature:.1f}°C")
                self.status_lbl.config(text="OK", foreground="green")

                # Cập nhật đồ thị
                self.update_chart(temperature, humidity)

                return {
                    "humidity": humidity,
                    "temperature": temperature
                }

            except Exception as e:
                self.status_lbl.config(text="Parse error", foreground="red")
                self.app.log(f"Sensor {self.sensor_id} parse error: {e}")
                return None

        else:
            self.status_lbl.config(text="Short frame", foreground="red")
            return None

    # ---------- WRITE REGISTER ----------
    def write_register(self):
        """Ghi 1 thanh ghi Modbus (0x07D0 Slave ID, 0x07D1 Baud)."""
        if not self.running:
            messagebox.showwarning("Warning", f"Sensor {self.sensor_id} chưa Start.")
            return False

        if not self.shared_port or not self.shared_port.connected:
            messagebox.showwarning("Warning", "Shared COM chưa kết nối.")
            return False

        try:
            slave_id = int(self.slave_id_entry.get())
            reg_str = self.reg_entry.get().strip()
            reg = int(reg_str, 16) if reg_str.startswith("0x") else int(reg_str)
            value = int(self.value_entry.get().strip())
        except ValueError:
            messagebox.showerror("Error", "Register / Value không hợp lệ")
            return False

        # Build request ghi
        req = self.build_write_request(slave_id, reg, value)

        # Hiển thị TX
        self.tx_var.set(' '.join(f"{b:02X}" for b in req))
        self.app.log(f"Sensor {self.sensor_id} WRITE → TX: {self.tx_var.get()}")

        # Gửi
        response = self.shared_port.transceive(req, expected_min_len=8, timeout_ms=200)

        # Không có trả lời
        if not response:
            self.rx_var.set("(no response)")
            self.status_lbl.config(text="Write no resp", foreground="orange")
            return False

        # Hiển thị RX
        self.rx_var.set(' '.join(f"{b:02X}" for b in response))
        self.app.log(f"Sensor {self.sensor_id} WRITE ← RX: {self.rx_var.get()}")

        # Validate echo
        ok = len(response) == 8

        if ok:
            if reg == 0x07D0:  # Slave ID
                self.pending_slave_id = value
                self.config_status.config(text="Pending", foreground="orange")
                self.pending_lbl.config(text=f"S:{self.pending_slave_id} B:{self.pending_baudrate}")
                self.status_lbl.config(text="Write OK", foreground="green")
                self.app.log(f"Sensor {self.sensor_id}: pending Slave ID = {value}")

            elif reg == 0x07D1:  # Baud code
                actual_baud = BAUD_CODE_TO_RATE.get(value, 9600)
                self.pending_baudrate = actual_baud
                self.config_status.config(text="Pending", foreground="orange")
                self.pending_lbl.config(text=f"S:{self.pending_slave_id} B:{self.pending_baudrate}")
                self.status_lbl.config(text="Write OK", foreground="green")
                self.app.log(f"Sensor {self.sensor_id}: pending Baud = {actual_baud} (code={value})")

            else:
                self.status_lbl.config(text="Write OK", foreground="green")

        else:
            self.status_lbl.config(text="Write fail", foreground="red")

        return ok

    # ---------- APPLY PENDING CONFIG ----------
    def update_configuration(self):
        """Áp dụng pending Slave ID / Baudrate vào cấu hình hiện tại (local)."""
        if not self.running:
            messagebox.showwarning("Warning", f"Sensor {self.sensor_id} chưa Start.")
            return False

        # Set Slave ID mới
        self.slave_id_entry.delete(0, tk.END)
        self.slave_id_entry.insert(0, str(self.pending_slave_id))

        self.current_slave_id = self.pending_slave_id
        self.current_baudrate = self.pending_baudrate

        # Cập nhật UI
        self.config_status.config(text="Updated", foreground="green")
        self.pending_lbl.config(text=f"S:{self.pending_slave_id} B:{self.pending_baudrate}")

        self.app.log(
            f"Sensor {self.sensor_id}: Apply config → Slave={self.current_slave_id}, Baud={self.current_baudrate}"
        )

        return True


# ====== MAIN APP ======
class DualSensorClient:
    def __init__(self, root):
        self.root = root
        self.root.title("Client Shared RS485 - 1 USB → 2 Sensors (with Charts)")
        self.root.geometry("1100x750")

        self.shared_port = None
        self.running = True

        self.setup_gui()

        # Thread đọc cảm biến
        threading.Thread(target=self.read_loop, daemon=True).start()

    # =========================================================
    #                       GUI SETUP
    # =========================================================
    def setup_gui(self):
        # Frame COM
        com_frame = ttk.LabelFrame(self.root, text="Shared RS485 COM (1 USB → 2 Slave)", padding=8)
        com_frame.pack(fill=tk.X, padx=6, pady=6)

        ttk.Label(com_frame, text="COM Port:").grid(row=0, column=0, padx=4)
        self.com_entry = ttk.Entry(com_frame, width=10)
        self.com_entry.insert(0, "COM6")
        self.com_entry.grid(row=0, column=1, padx=4)

        ttk.Label(com_frame, text="Baud:").grid(row=0, column=2, padx=4)
        self.baud_entry = ttk.Entry(com_frame, width=10)
        self.baud_entry.insert(0, "9600")
        self.baud_entry.grid(row=0, column=3, padx=4)

        self.com_btn = ttk.Button(com_frame, text="Connect", command=self.toggle_com)
        self.com_btn.grid(row=0, column=4, padx=6)

        self.com_status_lbl = ttk.Label(com_frame, text="Disconnected", foreground="red")
        self.com_status_lbl.grid(row=0, column=5, padx=10)

        # Vai trò
        ttk.Label(
            self.root,
            text="Vai trò: PC = MASTER Modbus RTU • 2 cảm biến = Slave (chung bus RS485)",
            foreground="blue"
        ).pack(anchor="w", padx=8, pady=2)

        # Sensor Frames
        sensors_frame = ttk.Frame(self.root)
        sensors_frame.pack(fill=tk.X, expand=False, padx=6, pady=4)

        self.sensors = {}
        for sid in [1, 2]:
            panel = SensorPanel(sensors_frame, sid, None, app=self)
            panel.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=4, pady=4)
            self.sensors[sid] = panel

        # Log Console
        log_frame = ttk.LabelFrame(self.root, text="Log", padding=6)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        self.log_text = scrolledtext.ScrolledText(log_frame, height=10, font=("Consolas", 9))
        self.log_text.pack(fill=tk.BOTH, expand=True)

    # =========================================================
    #                       LOGGING
    # =========================================================
    def log(self, msg: str):
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_text.insert(tk.END, f"[{ts}] {msg}\n")
        self.log_text.see(tk.END)
        print(msg)

    # =========================================================
    #                   COM PORT CONTROL
    # =========================================================
    def toggle_com(self):
        """CONNECT hoặc DISCONNECT COM."""
        if not self.shared_port or not self.shared_port.connected:
            self.connect_com()
        else:
            self.disconnect_com()

    def connect_com(self):
        """Kết nối COM chung RS485."""
        port = self.com_entry.get().strip()
        try:
            baud = int(self.baud_entry.get().strip())
        except ValueError:
            messagebox.showerror("Error", "Baudrate không hợp lệ")
            return

        self.shared_port = SharedSerialPort(port, baud)

        if self.shared_port.connect():
            self.com_btn.config(text="Disconnect")
            self.com_status_lbl.config(text=f"Connected ({port}@{baud})", foreground="green")
            self.log(f"Kết nối {port} @ {baud} thành công")

            # Gán shared COM vào panel cảm biến
            for panel in self.sensors.values():
                panel.shared_port = self.shared_port

        else:
            self.com_status_lbl.config(text="Error", foreground="red")
            self.log(f"Lỗi kết nối {port}")

    def disconnect_com(self):
        """Ngắt COM."""
        for panel in self.sensors.values():
            panel.stop_sensor()
            panel.shared_port = None

        if self.shared_port:
            self.shared_port.disconnect()

        self.com_btn.config(text="Connect")
        self.com_status_lbl.config(text="Disconnected", foreground="red")
        self.log("Ngắt kết nối COM")

    # =========================================================
    #                   SENSOR READ LOOP
    # =========================================================
    def read_loop(self):
        """Vòng lặp đọc 2 sensor."""
        while self.running:
            for sid, panel in self.sensors.items():
                if panel.running and panel.shared_port and panel.shared_port.connected:
                    panel.read_sensor()

            time.sleep(READ_INTERVAL)

    # =========================================================
    #                       CLEAN UP
    # =========================================================
    def stop_all(self):
        """Thoát chương trình."""
        self.running = False
        self.disconnect_com()


# ====== APP ENTRY POINT ======
def main():
    root = tk.Tk()
    app = DualSensorClient(root)

    # Xử lý sự kiện đóng cửa sổ
    def on_close():
        try:
            app.stop_all()
        except:
            pass
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()


if __name__ == "__main__":
    main()
