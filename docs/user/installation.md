# Installing Trivim

## What you need

- Windows 10 or Windows 11, 64-bit
- About 300 MB of free space, plus room for your recordings
- An internet connection for transcription. Recording, playback, editing and export work without one.

You do not need Python, Node.js or FFmpeg.

## Install

1. Run `Trivim_Setup.exe`. You do not need administrator rights.
2. Windows may show "Windows protected your PC", because this version is not signed with a publisher certificate. If you got the file from a source you trust, choose **More info**, then **Run anyway**. To be sure the file is unchanged, compare its checksum with `Trivim_Setup.exe.sha256`:
   `Get-FileHash .\Trivim_Setup.exe`
3. Follow the steps. Trivim is added to the Start menu. The first start can take about 20 seconds.

If an antivirus program stops the installer, do not switch the protection off. Check the checksum, then report the file to the antivirus maker as a suspected false positive.

Trivim shows its pages with Microsoft Edge WebView2, which Windows 10 and 11 normally include. If it is missing, the installer downloads it from Microsoft.

## Update

Run the newer `Trivim_Setup.exe`. Your recordings, transcripts, settings and keys stay. Stop any recording first.

## Uninstall

Open **Settings > Apps** in Windows, choose **Trivim**, then **Uninstall**.

- Your recordings and transcripts are kept unless you tick **Delete the application data**.
- Provider keys stay in Windows Credential Manager. To remove them, choose **Remove key** on Trivim's Providers page before you uninstall, or delete the entries whose name contains `Trivim ASR provider` in Credential Manager.

## Where things are

| What | Where |
|---|---|
| Program | `%LOCALAPPDATA%\Trivim` |
| Recordings, transcripts and settings | `%LOCALAPPDATA%\com.trivim.desktop` |
| Logs | `%LOCALAPPDATA%\com.trivim.desktop\logs` |
| Provider keys | Windows Credential Manager |

To back up your library, quit Trivim and copy the `com.trivim.desktop` folder.
