# Brag Plan: Vidyut (TERRA) — live dashboard walkthrough

## What is this app?
Vidyut (repo: TERRA) is a hybrid solar + wind forecasting control room: the next 48 hours with an 80% range, per-hour confidence, alerts, battery dispatch, what-if scenarios and deviation-charge estimates, for a virtual plant at a real site near Dewas, Madhya Pradesh.

## The angle
A real person using the real product. Every frame of the app is a screen recording of the running dashboard (production build, replay run issued 10 Apr 05:30 IST) with a real mouse cursor, real hover tooltips, real clicks and real page changes. Graphics are limited to a title, a short caption per stop, camera push-ins and an outro. Nothing on screen is mocked up.

## Hook (first 2 seconds)
"Tomorrow's power, hour by hour." on paper, then the dashboard window rises into place and the cursor starts moving.

## User journey (all recorded live)
1. Control Room: dismiss the setup prompt, read the headline (812 MWh expected, 504 MWh backup), scrub the 48 h chart (tooltip shows Hybrid / Solar / Wind / Demand), switch layers with "Hybrid only" and back, see the confidence strip.
2. Models & Accuracy: the table on days the models never saw; toggle "All hours" and "Daylight only".
3. Alerts: filter to "Warning".
4. Battery dispatch: switch to "No battery" (523.2 MWh backup), back to "Vidyut advisor" (504.2 MWh).
5. What-if: click "Monsoon cloudy day"; sunlight and wind sliders move, energy/backup/cost/CO2 update.
6. Deviation shield: estimated charges table, "Illustrative rates" badge.

## Outro
Vidyut. Hybrid solar and wind forecasting. Weather data by Open-Meteo.com (CC BY 4.0). Virtual digital-twin plant at a real location, calibrated on real data.

## Tone
- Preset: app-store / polished
- Creative direction: quiet premium SaaS product demo, "a real person using it"
- Interpretation: real footage is the hero; slow camera push-ins toward whatever the cursor is about to touch; short quiet captions; no hype copy.

## Format: landscape, 1920x1080
## Duration: about 30 s (longer than the usual 15-25 s window on purpose: six real product stops need to be seen being used; idle waits are sped up 1.5-2.7x)

## Visual identity (from the project)
- Paper #edf0e8, surface #fafbf7, ink #17251e, accent #1e5a43, dark #0f1512 / #5fc49a
- Geist + Geist Mono (the app's own fonts)

## Honesty notes
- Demo data is the app's own recorded replay run (no personal data). No credentials, tokens or account info appear; the "Sign in" button is visible but never used.
- Deviation charges are labelled illustrative, as in the app. The plant is a virtual digital twin at a real location.

## Audio direction
- Role: warm bed with sparse, motion-matched accents
- Music: happy-beats-business-moves-vol-12 (109.96 BPM)
- Music cue guidance: bundled preset read. Strong cue 26.74 s locks the outro; beats 0.56 / 1.09 for the title lines; beat 2.19 for the start of the demo.
- Audio-reactive: subtle background glow from music RMS; no waveforms.
- SFX: soft click on every real click in the recording (timestamps come from the recorder's event log), one soft impact when the window rises, bell on the outro logo.
- Restraint: nothing loud; clicks are quiet.

## Storyboard (final timeline)
| Time | Scene |
|---|---|
| 0.0-2.05 | Hook: title, window rises |
| 2.05-10.49 | Control Room: headline, chart tooltip scrub, layer toggle |
| 10.49-14.61 | Models & Accuracy, All hours / Daylight only |
| 14.61-17.06 | Alerts, Warning filter |
| 17.06-20.06 | Dispatch, No battery then advisor |
| 20.06-24.06 | What-if, Monsoon cloudy day |
| 24.06-26.76 | Deviation shield |
| 26.74-30.0 | Outro |
