@echo off
rem 双击启动俄罗斯方块（无控制台窗口）；找不到内置路径时回退到 PATH 里的 pythonw
set "PYW=C:\Users\teddy\AppData\Local\Programs\Python\Python315\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw"
start "" "%PYW%" "%~dp0tetris.py"
