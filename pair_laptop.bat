@echo off
title ULTRON Mark L - Pair Remote Laptop Node
cls
echo ================================================================
echo   ULTRON MARK L - REMOTE LAPTOP NODE PAIRING PROTOCOL
echo ================================================================
echo.
python -c "
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
try:
    s.connect(('8.8.8.8', 80))
    ip = s.getsockname()[0]
except:
    ip = '127.0.0.1'
finally:
    s.close()
print(f'Master PC IP Address: {ip}')
print('')
print('RUN THIS SINGLE COMMAND ON YOUR LAPTOP (Terminal / PowerShell / CMD):')
print('--------------------------------------------------------------------')
print(f'python ultron_laptop_node.py --master {ip}')
print('--------------------------------------------------------------------')
print('')
print('Tip: Copy scripts/ultron_laptop_node.py to your laptop and run it.')
"
echo.
echo Press any key to exit...
pause >nul
