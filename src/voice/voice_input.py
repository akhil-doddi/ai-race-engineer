"""
Microphone input — captures driver speech and converts it to text.

Voice is an I/O concern. The rest of the system never opens the mic.
Push-to-talk is opt-in (`--ptt`): Enter, then speak. Always-on listen is
the default voice path. The main loop must not call listen() while the
radio is speaking — that is the feedback loop this module cannot prevent
on its own.
"""

import speech_recognition as sr

# Single Recognizer instance — reused across all calls.
_recognizer = sr.Recognizer()


def listen() -> str:
    """
    Open the microphone, capture a spoken utterance, and return transcribed text.

    Blocks until speech is detected and processed.
    Returns an empty string on failure so the caller can simply continue
    the loop without special error handling.
    """
    try:
        with sr.Microphone() as source:
            print("\n🎙️  Speak...")
            audio = _recognizer.listen(source)
        return _recognizer.recognize_google(audio)
    except sr.UnknownValueError:
        print("Say again, say again.")
        return ""
    except Exception as e:
        print(f"Voice input error: {e}")
        return ""
