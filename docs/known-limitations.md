# Known limitations

## Not yet verified

- Only Deepgram's live text has been used for real, with English from a video. File transcription and the other providers have not.
- No voice has been recorded through a microphone yet, because the headset used on the development computer has one plug and that computer has separate sockets. Laptop, USB, wired and Bluetooth microphones have all been tested with simulated devices only.
- Speaker labels have not been tried on a real recording with two or more people, for files or live text.
- Windows 11, and a computer without developer tools, have not been tried.
- Recordings of several hours have not been tried. The 4-hour limit is tested only with a simulated clock.
- The delay between speech and live text has not been measured.
- Hindi and Marathi accuracy is unknown for every provider.

## By design in this version

- The installer is not signed, so Windows SmartScreen may warn, and antivirus programs may be stricter.
- Live text works with OpenAI, Deepgram and AssemblyAI only.
- Speaker labels in live text work with Deepgram only. They are numbers, not names, and cannot be renamed. After a dropped connection one person can get a second number.
- Recordings sent in several parts get no speaker labels, because numbering restarts in each part. For Deepgram that is over 2 hours.
- OpenAI returns no times or speakers for files, so those transcripts cannot be exported as SRT or VTT.
- Google Cloud and Sarvam AI take short pieces only. Long recordings are cut at pauses, and a word at a cut may be lost.
- One recording can last up to 4 hours.
- A headset with one plug gives no voice in a separate microphone socket, although Windows and Trivim list it. No program can change that. Trivim warns after 8 silent seconds.
- If the microphone is unplugged, the recording stops and what was recorded is kept. Trivim does not move to another microphone by itself.
- Where Windows offers "Stereo Mix" as a recording device, Trivim lists it as a microphone, although it carries the computer's own sound.
- If the default output device changes during a recording, Trivim keeps recording the first one.
- System audio cannot be limited to one program.
- If Windows' own audio service hangs, starting a recording waits without a message. Restart the computer.
- There is no automatic update. Run the newer installer instead.
- Uninstalling leaves provider keys in Windows Credential Manager unless they are removed in Trivim first.
- The first start after installing can take about 20 seconds.
