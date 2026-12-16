# Test report, Trivim 1.0.0

16 December 2026. Windows 10 Pro 22H2 (build 19045), 64-bit, with Kaspersky 21.27 switched on throughout.
Installer: `release/Trivim_Setup.exe`, SHA-256 `d6ef717c69c47c5d6252fc706cfde253a0d6becf9f565d3025241fd7eba045dd`.

**Trivim is not finished by its own acceptance criteria.** No voice has been recorded or transcribed through a microphone, transcribing a file with a real provider has not succeeded yet, speaker labels have not been tried on real voices, and Windows 11 and a clean computer are untested.

## Automated tests

| Suite | Result |
|---|---|
| Backend (pytest) | 152 passed, 0 failed |
| Frontend (Vitest) | 19 passed, 0 failed |
| TypeScript check and production build | Passed |
| Rust `cargo check` and release build | Passed |
| Rust unit tests | None exist. The shell is covered only by the app tests below. |
| `cargo fmt`, `cargo clippy` | Not run, not installed |

The backend tests use sample provider replies and simulated microphones. They do not show that any provider or microphone works. One test uses real hardware: it plays a tone and records it as system audio.

## The installed app

These checks ran on build `14e0d03e`. The current build differs in how provider certificates are checked, in speaker labels for live text, and in the microphone checks described below. Its packaged service was started and answered, but the checks below were not repeated, because the computer now holds a real library.

The installer was run silently. The app was started with a `PATH` holding only Windows folders, so it could not borrow Python, Node.js or FFmpeg. It was driven through its own window by a script.

| Check | Result |
|---|---|
| Installs without administrator rights; all 249 service files, FFmpeg and licences arrive | Passed |
| Start menu shortcut and Windows uninstall entry are created | Passed |
| Starts its own packaged service | Passed, ready after 19 s on the first start |
| Imports MP3, WAV, M4A, FLAC, AAC, OGG, MP4, MOV and WEBM; refuses a fake MP3 | Passed |
| Settings and diagnostics; start at sign-in is registered | Passed |
| OpenAI is reached over TLS and refuses a fake key | Passed |
| Key is stored in Windows Credential Manager and removed again | Passed |
| System audio is recorded, with the test sound in it, and plays | Passed |
| Both sources give microphone, system and mixed files | Passed |
| Deleting a recording removes its files | Passed |
| Service ends when the app is killed; the interrupted recording is recovered | Passed |
| TXT, DOCX, PDF, SRT and VTT export, from a sample transcript | Passed |
| Installing over a running recording | Recording saved and service closed before files were replaced, according to the log. The scripted check was cut short because the app was opened by hand at that moment. |
| Uninstall with "delete data" | Passed with the previous build, which has the same uninstaller script. Program and data folders were gone. |
| Uninstall while running, keeping data by default, reinstall | **Not tested.** The computer now holds a real key and library, which the test would disturb. |
| Installer and uninstaller windows, clicked by hand | **Not tested** |

## Real transcription

Made by the user in the installed app with their own Deepgram key.

| Attempt | Result |
|---|---|
| Live text, microphone and system audio, 2 min 24 s, language detected automatically | **Passed for system audio.** 35 timed passages of English speech from a video, readable throughout, with a few words missing or wrong where passages join. No passage came from the microphone, which was silent (-85 dB). |
| Live text, system audio from the LG display, 1 min | No speech found, which is correct: the recording is completely silent. The sound was playing through another device. |
| File, 11 s MP3 | Failed: Deepgram could not be reached. Cause found and fixed, see below. Not tried again yet. |

Trivim stores each passage as Deepgram sends it, so the missing words most likely come from Deepgram's live mode.

## Speaker labels

| Step | Files | Live text |
|---|---|---|
| Asked for in the request | Yes, when **Label speakers** is on | Added in this build, when **Label speakers** is on |
| Read from the reply, saved, shown, kept in edits and exports | Automated tests with sample replies | Added in this build; automated tests with sample replies |
| Two or more real people | **Not tested** | **Not tested** |

The real Deepgram session above did not ask for speaker labels, so its 35 passages have none. It says nothing about how well Deepgram tells people apart.

## Microphone

**Not verified with a real voice.** No voice reaches Windows from the headset that was available.

### Why the headset is silent

The headset has one plug for both sound and microphone. The computer, a Dell Precision Tower 7910, has separate microphone and headphone sockets at the front ([Dell's guide](https://www.dell.com/support/kbdoc/en-au/000125664/precision-t7910-workstation-visual-guide-to-your-computer)), and Windows reports the one in use as a pink, microphone-only socket. Such a socket senses the plug, so the microphone is listed, but its contacts do not meet the headset's microphone contact.

The user spoke into the headset for 10 seconds while two programs listened at once: Trivim's own recorder, measured at every stage, and a separate test that calls Windows' audio interface (WASAPI) directly and shares no code with Trivim.

| Typical level (median of 50 ms blocks, dB) | Quiet | Speaking |
|---|---|---|
| Separate WASAPI test | -94.0 | -93.8 |
| Trivim 1: audio callback | -92.9 | -92.8 |
| Trivim 2: recorder | -92.9 | -92.8 |
| Trivim 3: saved file | -92.9 | -92.8 |
| Trivim 4: 16 kHz audio for the provider | -95.1 | -95.0 |

Speech should raise this by 30 dB or more. It is missing in Windows' own data, before Trivim receives anything. The fixed difference of about 1 dB between the first two rows comes from rounding to 16 bits at the noise floor.

| Possible fault in Trivim | Finding |
|---|---|
| Wrong device | Ruled out: Windows has one active recording device, and Trivim opened it |
| Format, sample rate, channels | 48 kHz, 2 channels, 16 bit. The separate test was equally silent in shared mode, with driver effects off, and in exclusive mode (those two without anyone asked to speak). |
| Audio lost or blocked | 200 of 200 blocks in 10 s, longest gap 63 ms, the same level at callback, recorder and file |
| Signal damaged on the way | Ruled out: the click of pulling the plug reached the saved file at almost full level (-0.8 dB) |
| Unplugging | Reported correctly. Reconnecting was not measured: the step was run before Windows saw the plug again. |
| Muted | No. Comparing with a muted microphone was skipped with the step below. |

Open point: Windows' Microphone Boost is at 0 of 36 dB. The user chose not to raise it for the test, so it is not proven that more boost would not help. A normal microphone is well above the noise even without boost.

### Checks

| Check in the current build | Kind of test | Result |
|---|---|---|
| With no microphone, the packaged service and the pages explain it and do not start | Real, this computer | Passed |
| System audio through the packaged service | Real, this computer | Passed with the previous build, `87d7a408`. **Not repeated with the current one**, see below. The two differ only in the wording of one message. The automated test that records a real tone passed with the current code at 18:22. |
| Listing, Windows default, choosing another; 1, 2 and 4 channels at 16, 44.1 and 48 kHz | Simulated | Passed |
| Microphone test: hears sound, reports silence, reports unplugging, saves nothing | Simulated | Passed |
| Warning during and after a silent recording; unplugging keeps the audio | Simulated | Passed |
| Explanation when Windows blocks the microphone | Simulated | Passed |
| A voice through a real microphone, saved and transcribed | Real | **Pending** |

**Windows audio stopped working during the last check.** After 18:23 neither output could be opened. Windows logged its own audio process (`audiodg.exe`) as hung at 18:27, and the Windows Audio service crashed at 18:32. After it restarted, even a plain playback request without any Trivim code was refused. The Windows logs of the last 14 days show no earlier case, so the tests or the repeated plugging may have set it off. The computer needs a restart. While Windows hung, Trivim waited without a message and its service could not close by itself.

The packaged service ran with a `PATH` holding only Windows folders. The new installer itself was not run, because the computer holds a real library and Trivim was open.

## Faults found and fixed in this round

| Fault | Fix |
|---|---|
| A silent microphone was recorded without a word | Warning after 8 seconds and on the saved recording, plus a microphone test |
| A microphone blocked by Windows looked like any other failure | The Windows privacy setting is read, and the message says where to change it |
| Opening Settings could crash the local service, because PortAudio was started from two threads at once | One lock around PortAudio, with a test |
| Every provider call failed in the packaged app, though not in development. The Python used for packaging needs a certificate file that was left out. | The file is now packaged |
| The installed app blocked Tauri's faster route between window and shell, which then used a slower one | The route is allowed in the content policy |
| Uploads failed at random (OpenAI in 8 of 14 tries) because Kaspersky inspects secure connections with its own certificate, which Windows trusts but Trivim's upload code did not | Windows' certificate list is used. Checking stays on. 40 of 40 connections then succeeded. |
| The installer looked for a running Trivim under an incomplete path | Full path used |
| Library filters ran off the right edge; a length could read one second too long | Fixed |

## Kaspersky

| | |
|---|---|
| File | `work\tauri-target\release\build\trivim\3fdbc6da7889126e\out\build_script_build.exe` |
| Detection | `PDM:Trojan.Win32.Generic`, from behaviour analysis, not a known-malware signature |
| Action | Process ended at 15:13:47, file deleted at 15:15:24, with a backup copy in quarantine. The files it had copied were rolled back. |
| What the file is | A helper that Rust compiles during the build. It is not part of the installer. |
| Why it was flagged | Probably because a new, unsigned program copied about 250 programs and libraries in a row |

Evidence that this is a false positive: our part of the helper is three lines that call `tauri-build`. The checksums of all 433 Rust packages in the lock file, and of the 238 downloaded ones, match crates.io. Only Kaspersky can confirm it officially.

Resolution: the build no longer makes that copy, which a release does not need. Protection stayed on and no exclusion was added. Neither the final installer nor the installed app has been flagged. Nothing needs to be restored from quarantine. If it happens again, send the quarantined file to Kaspersky at https://opentip.kaspersky.com as a suspected false positive. The lasting remedy for users is to sign the installer with a code-signing certificate.
