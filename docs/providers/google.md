# Google Cloud Speech-to-Text: file transcription

Checked against the official documentation on 2026-12-16 (`https://docs.cloud.google.com/speech-to-text/docs/models/chirp-3`, `/docs/sync-recognize`, `/quotas` and the V2 REST reference, `https://developers.google.com/identity/protocols/oauth2/service-account`, `https://cloud.google.com/speech-to-text/pricing`). Status: implemented, tested against sample replies, **live test with a real key pending**.

| Topic | Finding |
|---|---|
| Sign-in | Service account key (JSON). Trivim signs a request with it and receives an access token from `https://oauth2.googleapis.com/token`. |
| Files | `POST https://us-speech.googleapis.com/v2/projects/{project}/locations/us/recognizers/_:recognize` |
| Model | `chirp_3` |
| Limits | 60 seconds and 10 MB per request. Longer requests need the audio in a Cloud Storage bucket, which Trivim does not use. |
| Languages | `auto`, or a code such as `hi-IN`. Hindi is named in the model's documentation; Marathi appears in the summary list. |
| Timestamps | Per word |
| Live | Offered only over gRPC. Not implemented, so Google Cloud is not listed under Live text. |
| Price | $0.016 per minute for standard V2 recognition. No separate price is listed for `chirp_3`. |

## How Trivim uses it

- Audio is cut at pauses into parts of at most 55 seconds. A word may be lost or split where no pause exists.
- Speaker labels are not offered: they would restart in every part.
- From the key file only `project_id`, `client_email` and `private_key` are kept. The token address is fixed, so an altered key file cannot send the request elsewhere.
- The account needs the role `roles/speech.client` ("Cloud Speech Client"), and the Speech-to-Text API must be enabled for the project.
