# Voice evaluation: languages, interruptions and plant noise

The idea-round reviewers asked us to *"test Telugu and Hindi mid-sentence interruptions in real 85 dB plant noise"*. This document explains how we tested that, what we found, what we fixed, and what is still open.

Raw results: [`eval/out/report.md`](../eval/out/report.md) and [`eval/out/results.json`](../eval/out/results.json).

## Summary

| | Result |
|---|---|
| Test runs passed | **26 of 27** |
| Clean speech | 9 of 9 |
| Plant noise at 5 dB SNR | 8 of 9 |
| Plant noise at 0 dB SNR (noise as loud as the voice) | 9 of 9 |
| Interruptions handled | 3 of 3 |
| Median time from end of speech to first spoken word | 1.8 s |

```mermaid
xychart-beta
    title "Runs passed by noise level"
    x-axis ["Clean", "5 dB SNR", "0 dB SNR"]
    y-axis "Runs passed (of 9)" 0 --> 9
    bar [9, 8, 9]
```

## What we tested

**Test set** ([`eval/testset.json`](../eval/testset.json)): eight questions a technician would ask, plus one interruption.

| Clip | Language | What is said | Pass if the agent calls |
|---|---|---|---|
| te_vibration | Telugu | "Kiln ID fan vibration is high, what did we do last time?" | status, knowledge or history, on KL2-IDF-01 |
| hi_stock | Hindi | "Is the 22220 DE bearing for the kiln ID fan in stock?" | `check_spare_stock` for 22220 |
| hinglish_temp | Hinglish | "Kiln ID fan ka bearing temperature kitna hai abhi?" | `get_asset_status` on KL2-IDF-01 |
| te_history | Telugu | "Tell me the raw mill bag house fan history" | history or knowledge, on RM2-BHF-01 |
| hi_pump | Hindi | "Coal mill lube oil pump pressure is low, what should I do?" | status or knowledge, on CM2-PMP-02 |
| en_wo | Indian English | "Raise a work order to replace the DE bearing on the kiln two ID fan" | `propose_work_order` on KL2-IDF-01 |
| ta_cooler | Tamil | "What is cooler fan three's vibration?" | `get_asset_status` on CL2-CF-03 |
| mr_vibration | Marathi | "What is the kiln ID fan's vibration?" | `get_asset_status` on KL2-IDF-01 |
| hi_interrupt | Telugu, then Hindi | Telugu question; while the agent answers, "Ruko, pehle bearing temperature batao" (stop, first tell me the bearing temperature) | agent stops, then `get_asset_status` on KL2-IDF-01 |

Each clip is played in three conditions: clean, 5 dB SNR and 0 dB SNR, so 27 runs in all.

**Why "right tool on the right machine" is the pass mark.** In a voice agent for maintenance, the costly mistake is acting on the wrong machine or answering without data. If the agent calls the right tool for the right asset, the answer that follows is grounded in that asset's real readings and documents. A run passes only when the machine or part in the tool call resolves to the expected asset.

## How the test works

```mermaid
flowchart LR
    A["testset.json<br/>9 utterances,<br/>5 languages"] --> B["Cloud Text-to-Speech<br/>te-IN, hi-IN, ta-IN,<br/>mr-IN, en-IN voices"]
    B --> C["Mix with plant noise<br/>clean, 5 dB, 0 dB SNR<br/>noise before and after speech"]
    N["Plant noise<br/>synthetic, or a real<br/>16 kHz recording"] --> C
    C --> D["Stream at real speed<br/>40 ms frames<br/>into a fresh Live session"]
    D --> E["Gemini Live<br/>gemini-3.8-live<br/>same config, prompt<br/>and tools as the app"]
    E --> F["Record: transcript heard,<br/>tool calls and args,<br/>first-audio time,<br/>interruption"]
    F --> G["Judge: right tool +<br/>right machine or part"]
    G --> H["report.md<br/>results.json"]
```

1. **Speech.** `eval/make_audio.py` turns each utterance into speech with Google Cloud Text-to-Speech in the matching Indian voice.
2. **Noise.** The same script mixes the speech with plant noise. Without a recording it synthesises cement plant floor noise: a fan blade-pass tone around 118 Hz, motor hum at 100, 150 and 300 Hz, low rumble, random metal impacts and hiss. The noise starts 0.6 s before the speech and runs 1.6 s after it, so the agent has to find the speech inside continuous noise.
3. **Level.** Noise is scaled by speech-to-noise ratio. At 5 dB the voice is a little louder than the noise. At 0 dB they are equally loud at the microphone. We used 0 dB as the hard case standing in for a loud floor near 85 dB, where shouted speech and machine noise reach a headset mic at similar levels. A calibrated recording from a real plant would pin this down (see limits).
4. **Real time.** `eval/run_eval.py` streams each file at real speed in 40 ms frames, like a live microphone, into a fresh Gemini Live session that uses the app's exact configuration, system prompt and tools. Tools run against the deployed maintenance API.
5. **Interruption.** For the interruption clip, the runner waits until the agent's first audio arrives, lets it talk for 0.8 s, then streams the Hindi interruption over it. The run passes only if Gemini reports the interruption and the next tool call is correct.
6. **Latency.** Measured from the end of the speech in the file to the first audio byte from Gemini. It includes the 500 ms end-of-speech silence wait and any tool calls before the agent starts talking.

## Results in detail

### By language

| Language | Runs passed |
|---|---|
| Telugu | 5 of 6 |
| Hindi and Hinglish (including the interruption) | 12 of 12 |
| Tamil | 3 of 3 |
| Marathi | 3 of 3 |
| Indian English | 3 of 3 |

### Latency

| Condition | Median | Fastest | Slowest |
|---|---|---|---|
| Clean | 1824 ms | 1743 ms | 4448 ms |
| 5 dB SNR | 1789 ms | 1740 ms | 3806 ms |
| 0 dB SNR | 1826 ms | 1731 ms | 4565 ms |

Noise did not slow the agent down. The slow runs (3.5 to 4.6 s) are turns where the agent called two tools in a row before speaking, for example status and then the troubleshooting manual for the lube oil pump.

### What the model heard

The transcripts show how hard 0 dB is. Gemini often mis-transcribed the machine name and still picked the right asset and tool, because the agent resolves names against the plant's asset list:

| Said | Heard at 0 dB (first run) | Result |
|---|---|---|
| "Kiln ID fan ka bearing temperature kitna hai" | "Gilgit-Baltistan ka barometer kitna hai" | correct asset |
| "Cooler fan moonrin vibration" | "Kohler sink moonrin vibration" | correct asset |
| "Coal mill lube oil pump" | "Coal me lu wal pump" | correct asset |

## What we fixed because of the test

The first run (before the fix) scored 7 of 9 clean, 9 of 9 at 5 dB and 7 of 9 at 0 dB. One clip failed in two conditions: "Raw Mill Bag House fan" in Telugu speech was heard as "Ramul Bhaag House fan", and the exact-match lookup found nothing. The agent then searched the knowledge base three times and took 9 seconds.

We changed `plant.find_asset()` to fall back to fuzzy matching on letters only, and when nothing matches, to return the list of known machines with a hint to ask the technician. We also told the agent to check status and knowledge whenever a symptom is described.

```mermaid
xychart-beta
    title "te_history clip: runs passed (of 3)"
    x-axis ["Before fix", "After fix"]
    y-axis "Runs passed" 0 --> 3
    bar [1, 2]
```

| Run | Clean | 5 dB | 0 dB | Total |
|---|---|---|---|---|
| Before the fix | 7 of 9 | 9 of 9 | 7 of 9 | 23 of 27 |
| After the fix | 9 of 9 | 8 of 9 | 9 of 9 | **26 of 27** |

The one remaining miss is the same clip at 5 dB. There, Gemini heard "Ramillies Vyak House plan history" and, instead of calling a tool, asked the technician which machine they meant. For a maintenance agent, asking is the safer behaviour, but the test counts it as a miss because no tool was called.

Model behaviour varies a little between runs, so a clip that passes once can miss once. Numbers from a single run of 27 should be read as a strong signal, not a precise accuracy figure.

## Honest limits

* **The noise is synthetic.** It is modelled on a cement plant (fan tone, hum, impacts) and mixed at measured levels, but it is not a recording from a working plant. Put a 16 kHz mono recording at `eval/audio/plant_noise.wav` and rerun to replace it.
* **The voices are text-to-speech.** Real technicians speak faster, with accents and more code-mixing. Recording ten real people saying the same lines is the next step.
* **One interruption pattern.** We tested one interruption (Hindi over a Telugu answer) in three noise conditions. More patterns (interrupting during a read-back, during a tool call) are worth adding.
* **Latency is 1.8 s, not under 1 s.** About 500 ms is the end-of-speech wait, which we keep high on purpose so plant noise does not trigger false turns. Speaking a short acknowledgement while tools run is the next change.

## Reproduce

```bash
pip install -r requirements.txt
gcloud auth application-default login
python eval/make_audio.py
CMMS_BASE_URL=https://<service>/api/cmms GOOGLE_CLOUD_PROJECT=<project> python -m eval.run_eval
cat eval/out/report.md
# one clip only:
ONLY=te_history python -m eval.run_eval
```
