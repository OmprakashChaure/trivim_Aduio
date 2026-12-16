"""Speech-to-text provider adapters."""
from app.providers.assemblyai import AssemblyAIProvider
from app.providers.base import ASRProvider
from app.providers.deepgram import DeepgramProvider
from app.providers.elevenlabs import ElevenLabsProvider
from app.providers.google import GoogleProvider
from app.providers.openai import OpenAIProvider
from app.providers.sarvam import SarvamProvider
from app.providers.speechmatics import SpeechmaticsProvider


def all_providers() -> list[ASRProvider]:
    return [
        OpenAIProvider(), DeepgramProvider(), GoogleProvider(), AssemblyAIProvider(),
        ElevenLabsProvider(), SpeechmaticsProvider(), SarvamProvider(),
    ]
