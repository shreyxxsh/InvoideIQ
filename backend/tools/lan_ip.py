"""Print this PC's address on the local network (used by start_invoiceiq_wifi.bat)."""
import socket

try:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.connect(("10.255.255.255", 1))          # no packet is sent; this only picks the outgoing interface
    print(s.getsockname()[0])
except OSError:
    print("127.0.0.1")
