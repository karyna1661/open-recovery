@echo off
rem Builds "Open Recovery.exe" with the C# compiler that comes with Windows. Nothing is downloaded.
cd /d "%~dp0"
"%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /optimize+ /win32icon:icon.ico /r:System.Windows.Forms.dll "/out:..\Open Recovery.exe" launcher.cs
