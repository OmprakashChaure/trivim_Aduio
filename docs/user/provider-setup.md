# Setting up a provider

Trivim uses your own account, and the provider bills you directly. Open **Providers** in Trivim, paste the key and choose **Save key**. The key goes to Windows Credential Manager and is never shown again. Never send a key to anyone by chat or email.

Only Deepgram's live text has been proven with real speech in this version. Start with one short recording and check the result.

## Which one

Prices are the published ones on 16 December 2026, in US dollars unless noted. Check the provider's page before relying on them.

| Provider | Files | Live text | Times | Speakers | Hindi and Marathi | Price for files |
|---|---|---|---|---|---|---|
| OpenAI | Yes | Yes | Live only | No | Not stated in the documentation | 0.0045 per minute |
| Deepgram | Yes | Yes | Yes | Files and live | Yes | 0.0043 to 0.0052 per minute |
| AssemblyAI | Yes | Yes | Yes | Files only | Yes | 0.21 per hour |
| Google Cloud | Yes | No | Yes | No | Yes | 0.016 per minute |
| ElevenLabs | Yes | No | Yes | Yes | Not stated on the pages checked | 0.20 per hour |
| Speechmatics | Yes | No | Yes | Yes | Yes | 0.75 per hour |
| Sarvam AI | Yes | No | Yes | No | Yes | ₹0.49 per minute |

Google Cloud accepts 60 seconds and Sarvam AI 30 seconds at a time. Trivim cuts longer recordings at pauses. For long meetings, the other providers are the better choice.

## Getting a key

Each card in Trivim has a link to the provider's setup page.

- **OpenAI, Deepgram, AssemblyAI, ElevenLabs, Speechmatics, Sarvam AI:** sign in on the provider's site, create an API key and paste it into Trivim. Most need a payment method or credit first.
- **Google Cloud** uses a key file instead:
  1. In the Google Cloud console, choose a project and turn on the **Cloud Speech-to-Text API**. Billing must be active.
  2. Create a service account and give it the role **Cloud Speech Client**.
  3. Create a key for it in JSON format. A file is downloaded.
  4. Open the file in Notepad, copy everything and paste it into Trivim.
  5. Delete the downloaded file. Anyone who has it can use your account.

**Test connection** checks the key without sending audio. Sarvam AI offers no such check, so its key is first used when you transcribe.

## Removing a key

Choose **Remove key** on the card. To stop a key from working anywhere, also delete it on the provider's site.
