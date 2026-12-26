# Silent Cinema Speaks

Phalke's *Raja Harishchandra* has no sound. This app gives its characters voices in 10 Indian languages and English, and lets you talk to them.

Made for the Sarvam Year-End Hackathon, Open Initiative track.

- **Watch:** pick a language and the scene plays with a voice for each character. Switch language mid-scene and the same line is said again.
- **Speak a line:** say or type something, and a character repeats it in the language you picked.
- **Ask the king:** King Harishchandra answers you.

The characters' dialogue is **imagined** and is labelled that way in the app. Lines marked *title card* come from the film's own cards.

## Sarvam APIs used

| Product | Model | What it does here |
|---|---|---|
| Text to speech | `bulbul:v4-flash` (Hindi), `bulbul:v3` (others) | A different voice for each character |
| Translation | `mayura:v1` | The script and your lines, in your language |
| Speech to text | `saaras:v4` | Hears the line you speak |
| Chat | `sarvam-105b-conversations` | The king's answers |

## Run it on your computer

You need Python 3. There is nothing else to install.

**Mac:** download this repository (green **Code** button, then **Download ZIP**), unzip it, and double-click `start.command`. It asks for your Sarvam key, then opens the app. The key is not saved. If macOS will not open the file, open Terminal, type `bash ` (with the space), drag `start.command` into the window and press Enter.

**Windows or Linux:** copy `.env.example` to `.env`, put your key after `SARVAM_API_KEY=`, then run `python3 run_local.py --open` (on Windows, `py run_local.py --open`).

With no key the app runs in **demo mode**: the whole flow works, voices are beeps and nothing is translated.

The film streams from the Internet Archive. To keep a local copy (about 56 MB), run `python3 get_film.py`.

## Put it online

The layout suits [Vercel](https://vercel.com): a static page in `public/` and one Python function in `api/`.

1. Import this repository as a new project, with the framework preset **Other**.
2. Under **Environment Variables**, add `SARVAM_API_KEY` with your key.
3. Deploy.

## Your key and your credits

- The key is read only by the server. It never reaches the page. `.env` is ignored by git.
- Each line is cached, so it is paid for once while the server's cache lasts.
- Visitors' lines are limited to 200 characters and 15 actions in 10 minutes. These counts are kept per server process, so they slow abuse down but are not a hard cap. To stop visitors spending credits, set `CUSTOM_LINES=off`.

## The film

The footage is the [Internet Archive item](https://archive.org/details/RajaHarishchandra1913), listed there as CC0: about 11 minutes of surviving reels. Some historians think these reels may come from Phalke's 1917 remake. The first scene of the script runs over the first 90 seconds.

## Files

```
public/        the page
api/voice.py   the server function that calls Sarvam
api/_scene.json  script, timings, voices and languages
run_local.py   local server
tests/         tests with a stand-in for Sarvam: python3 -m unittest discover -s tests
```

To change the dialogue or its timing, edit `api/_scene.json`.
