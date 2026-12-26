# Forge

A voice assistant for Windows. Say "hey Forge" and it answers out loud. Listening and speaking run on your PC; anything beyond simple commands is sent as text to Claude through Claude Code.

## Setup

Needs Windows 10 or 11, Python 3.12 or newer, and [Claude Code](https://claude.com/claude-code) installed and signed in (your own account; usage counts against it).

    git clone https://github.com/ibaadkhan-SQA/forge
    cd forge
    py -m pip install -r requirements.txt
    py download_models.py
    copy config.example.json config.json
    py hello_claude.py

Edit `config.json` to set your name, how to pronounce it, the voice and the model. To start at login, put a shortcut to `pythonw hello_claude.py` in the `shell:startup` folder.

## Read this before running it

Claude Code is run with `--dangerously-skip-permissions`, so it can run commands on your PC. `guard.py` asks for a spoken yes before common destructive actions, but it is a pattern list, **not a security boundary**. Misheard speech, or text in a file or web page it reads, could make it do things you did not want. Use it at your own risk.

## Memory

Things you ask it to remember are kept in `state/memory.txt` on your PC. Delete the file to forget. They are sent to Claude with each new conversation.

## WhatsApp voice notes (optional)

`voice_note.py "text"` sends a voice note in Forge's voice from the chat that is open in WhatsApp desktop. Nothing plays through your speakers. `open-chat.ps1 "name"` opens a chat first and saves a screenshot to check it; its click position may need adjusting for your screen.

1. Install [VB-Cable](https://vb-audio.com/Cable/), then check your default speaker and microphone, because the installer may change them.
2. List your microphone ids:

        Get-PnpDevice -Class AudioEndpoint -PresentOnly | Where-Object InstanceId -like '*{0.0.1.*' | Format-List FriendlyName, InstanceId

   The id is the part of `InstanceId` starting at `{0.0.1.`.
3. Add this to `config.json`, with your two ids and the screen position of WhatsApp's mic button:

        "voice_note": {"cable_mic": "{0.0.1.00000000}.{...}", "real_mic": "{0.0.1.00000000}.{...}", "button": [1881, 1041]}

Forge isn't told about these scripts automatically. Ask it to remember where they are and to confirm with you before sending.

## Tests

    py tests/test_phrases.py

## Licence

This code is MIT. The models and libraries it uses have their own licences (piper-tts is GPL-3.0). Claude and Claude Code are Anthropic products and are not open source.

## WhatsApp calls (experimental)

With a call already connected, `python call_agent.py "why you are calling"` talks to the other person in Urdu or English, then hangs up. It needs VB-Cable and the `voice_note` device ids in `config.json`. The hang-up fallback in `hangup.ps1` uses screen positions for one display layout. Spoken Urdu comes from Microsoft's online voice.
