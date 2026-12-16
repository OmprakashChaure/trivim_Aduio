# Using Trivim

Trivim keeps recordings on your computer and turns them into text through a speech-to-text provider you choose. You need your own account and key with at least one provider. See [Setting up a provider](provider-setup.md).

## Transcribe a file

1. Open **Add recordings**. Choose files or drop them on the page. MP3, WAV, M4A, FLAC, AAC, OGG, MP4, MOV and WEBM work. Trivim copies them to its library and leaves your originals alone.
2. Open the recording from the **Library**.
3. Pick a provider and the language. Choose the language yourself when you know it. **Label speakers** appears for providers that can tell speakers apart.
4. Choose **Transcribe**, then confirm the upload. Nothing is sent before you confirm.

You can go on working meanwhile, and cancel at any time. What the provider has already processed may still be billed.

## Record live

Open **Live capture** and choose a source:

- **Microphone**: your voice. Trivim starts with the Windows default microphone and lists the others. Choose **Test microphone** and say something: the meter should move. The test lasts up to 30 seconds, and nothing is saved or sent.
- **System audio**: everything playing through one output device, including notifications. It cannot pick out a single program.
- **Both together**: two separate tracks plus a mixed copy for playback.

Leave **Live text** off to record only and transcribe later. Turn it on to read along. Text still being worked out is shown in grey italics; finished text is plain. Live text works with OpenAI, Deepgram and AssemblyAI.

With Deepgram you can also turn on **Label speakers**, which Deepgram charges extra for. Trivim numbers the voices in the order they are heard, such as "Speaker 1", and does not know who they are. With **Both together**, each source has its own numbers. If the connection drops, numbering goes on with new numbers, so one person can appear under two.

While recording:

- If the microphone has given no sound for the first 8 seconds, Trivim says so and tells you what to check. A recording that stays silent is kept, with a warning.
- A red marker shows in the side bar on every page, and on the tray icon.
- **Pause** leaves a gap, which is listed on the recording's page.
- Closing the window keeps recording in the system tray, unless you turned that off in Settings. Stop from the app or from the tray icon's menu.
- If the connection drops, the recording goes on and live text reconnects. You can transcribe the whole recording afterwards.
- If the app or Windows stops unexpectedly, the audio recorded so far is recovered at the next start.

One recording can last up to 4 hours. Make sure everyone you record has agreed to it.

## Read, correct and play

Open a recording to see its transcript.

- Choose a time to play from there. The passage being spoken is marked.
- Correct text in place. Speaker labels stay with their passages and cannot be renamed. Choose **Save changes** when done.
- Each save keeps the version before it. **Earlier versions** brings one back, down to the provider's original text.

OpenAI returns no times or speakers for files. Such a transcript is shown as one text, without times to choose.

## Find things

The Library search looks in titles and in the text of every transcript. Choosing a result opens the recording at that passage. You can also filter by source, status, provider and date.

## Export

Below a transcript, pick a format and choose **Export**.

| Format | Good for | Needs times |
|---|---|---|
| TXT | Plain text | No |
| DOCX | Editing in Word | No |
| PDF | Sharing and printing | No |
| SRT, VTT | Subtitles | Yes |

Passages without times are left out of subtitles, and Trivim tells you how many.

## Delete

**Delete** removes a recording with its files and transcripts. **Delete transcript** keeps the recording. Neither can be undone. Audio already sent to a provider is covered by that provider's terms.

## If something goes wrong

| What you see | What to do |
|---|---|
| "Trivim's local service isn't running" | Choose **Restart service**. If it comes back, see the log folder named under **Settings > Diagnostics**. |
| No microphone is listed | Connect it, then choose **Look again**. Check that it is not turned off in the Windows sound settings. |
| The microphone is listed but silent | Check that it is not muted and that its level is turned up in the Windows sound settings. A headset with **one** plug for sound and microphone needs a combined headset socket, a splitter adapter (one headset socket to two plugs) or a USB adapter. In a separate microphone socket Windows lists it, but no voice arrives. Then choose **Test microphone**. |
| The microphone cannot be opened | In Windows, open **Settings > Privacy > Microphone** (Windows 11: **Privacy & security > Microphone**) and let desktop apps use it. Close programs that may be using it. |
| System audio records silence | Check that the sound plays through the output device chosen in Live capture. |
| The provider rejected the key | Open **Providers**, paste the key again and choose **Test connection**. |
| The provider is limiting requests | Wait a few minutes, then transcribe again. The recording is safe. |
| The disk is full | Free some space. A running recording stops and is saved when less than 200 MB is left. |

Logs hold no keys, audio or transcript text.
