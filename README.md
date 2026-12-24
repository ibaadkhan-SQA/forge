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

## Tests

    py tests/test_phrases.py

## Licence

This code is MIT. The models and libraries it uses have their own licences (piper-tts is GPL-3.0). Claude and Claude Code are Anthropic products and are not open source.
