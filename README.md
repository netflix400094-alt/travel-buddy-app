# Travel Buddy

An AI multi-agent trip planner for India that plans **door to door**: from your home to the
destination and back, with real distances, live train availability, rated attractions, a day-by-day
itinerary, an editable budget split, outfit + pose ideas per viewpoint, and a "read before you leave"
travel-notes sheet. It learns from every run (prices seen, tips mined, your edits).

## Run it

```powershell
.\setup.ps1     # once: python venv + pip deps + npm install
.\start.ps1     # backend :8000 + frontend :5173, opens the browser
```

The built app is also served by the backend alone: `cd frontend; npm run build` (outputs to
`backend/static`), start only the backend, and open http://127.0.0.1:8000. Avoid `uvicorn --reload`
on Windows; its file watcher can hang the server after many edits.

### Keys (in `.env`, all optional)
| Key | What it unlocks | Status |
|---|---|---|
| `GROQ_API_KEY` | AI reasoning: place scores, tips, day titles, advice. Models rotate on rate limits (`openai/gpt-oss-120b` → `qwen/qwen3.8-27b` → `openai/gpt-oss-20b`). | in use |
| `SERPER_API_KEY` | Google results for traveller pages (capped at 600 calls/month, cached 7 days) | in use |
| `TAVILY_API_KEY` | Full page text of traveller blogs for the review agent (capped at 250/month) | in use |
| `IRCTC_API_KEY` | **Live seat status** (irctc.dev, Google sign-in, 10,000 free calls). Free tier: 10 checks/minute, so each search checks the top few trains automatically (≤4/min) and every other class gets a "⚡ check live" button. ≤150 calls/day; one call covers 14 days. | in use |
| `RAPIDAPI_KEY` | Backup live seat source (IRCTC1 on RapidAPI). The free Basic plan has a tiny **monthly** quota and only covers some trains; the app stops using it for the month once RapidAPI says the quota is used. | in use (quota used for Nov) |
| `GEMINI_API_KEY` | AI backup | the current key needs billing on Google's side, so the app switches it off automatically |
| `ANTHROPIC_API_KEY` | Highest-quality AI, tried first when present | optional |
| `APP_PASSCODE` | Required to open the app over the internet (phone / hosting). Use on this PC never asks. | set by `go-online.ps1` |

After editing `.env`, click the AI badge (top right) or restart the backend. The **Agents** tab shows
which sources are active.

## The flow
1. **Start** — from city, home address, destination, travellers, who's going, style, date.
2. **Research** — Destination Scout + Review Analyst + Days Advisor run (20–40 s). You see rated
   places, warnings people wish they knew, and a suggested number of days with options.
3. **Days → Itinerary** — geographic clustering, opening hours, treks first, meals, sunrise/sunset,
   weather per day, golden-hour flags.
4. **Budget** — enter a total; the allocator splits travel / stay / food / local / shopping / buffer,
   checks it against a realistic minimum, and lets you drag sliders to edit (edits are learned).
5. **Transport** — door-to-door options with costs per leg and safety timing:
   bus + scooty · train + local hop (live waitlists, confirm chance) · ride a bike from home
   (daylight rule) · train to a nearby city + rent there · self-drive car · flight.
6. **Your plan** — stay tiers + areas, food, safety, outfits & poses, packing, travel notes with a
   booking timeline, sources, and a print/PDF button. Feedback per agent feeds the learner.

**Trains tab** — direct trains with per-class availability (erail shared cache) and confirmation
chance; when direct is waitlisted it searches two-leg routes via junctions with 1–9 h layovers.

## Agents
| Agent | Does |
|---|---|
| 🧭 Destination Scout | geocode origin/destination, Holidify attractions, Wikivoyage, Wikipedia images |
| ⭐ Review Analyst | reads web pages/snippets, scores places, mines tips & warnings |
| 📅 Days Advisor | suggested days from hours needed + LLM + Wikivoyage + learned history |
| 🗺️ Itinerary Architect | angular clustering, NN sequencing, timings, meals, daylight, weather |
| 💰 Budget Allocator | split by distance/days/style + learned preferences; realism check |
| 🚦 Transport Planner | hubs, OSRM distances, fare models, erail trains, options & ranking |
| 🏨 Stay · 🍛 Food · 🛡️ Safety · 📸 Style · 🎒 Packing · 📝 Travel Notes | finalisation |
| 🧠 Learner | records chosen costs, edits, days, feedback into the knowledge store |

Knowledge store: `backend/runtime/travelbuddy.sqlite3` (observations, tips, ratings, trips, runs,
feedback, HTTP + LLM caches). Delete it to start fresh.

## Data sources (all free, no keys), each with a backup
| Need | Primary | Backups |
|---|---|---|
| Geocoding | Open-Meteo geocoder | Nominatim → Photon → Wikivoyage/Wikipedia coordinates |
| Which "Manali"? | Wikivoyage page coordinates | Wikipedia |
| Reverse geocoding | BigDataCloud | Nominatim |
| Roads | OSRM (+25% India correction, ≥48 km/h floor, buses ≥40 km/h) | straight-line × 1.3 |
| Weather, daylight | Open-Meteo forecast | Open-Meteo archive (same dates last year) |
| Attractions, ratings, timings, fees | Holidify | Wikivoyage "See/Do" |
| Must-know warnings | Holidify "Must Know Before You Travel" | Wikivoyage "Stay safe / Get in / Get around" |
| Traveller pages | Serper (Google) and Tavily (page text) | DuckDuckGo (skipped while it shows a CAPTCHA), Bing, Mojeek |
| Trains, fares, waitlists | erail.in list + availability cache, live seats via irctc.dev | RapidAPI IRCTC1, then booking links (IRCTC, ixigo, ConfirmTkt) |

Providers that error out are skipped for an hour; successful answers and genuine misses are cached. Fuel prices: goodreturns with a
state fallback table. Ride-hail, bus, rental, stay and food prices are models blended with what the
system has observed before.

## Layout
```
backend/app/
  main.py        FastAPI routes          pipeline.py   stage orchestration
  llm.py         Groq/Anthropic/Gemini   memory.py     knowledge store (SQLite)
  http.py        cached polite client    config.py
  tools/         geo routing weather places reviews trains fares
  agents/        base research planning transport advisory
frontend/src/    React + Tailwind v4 + framer-motion (Plan, Trains, My trips, Agents)
```
## How timing works
Each transport option records when you reach the destination on day 1 and when you must leave on the
last day. Choosing an option re-times the itinerary: day 1 starts after arrival, the last day ends
before departure, overnight arrivals at small stations wait for the first bus, and places with
split opening hours (e.g. 7–10 AM and 3–5 PM) are slotted into a window that fits. Places a trusted
note says are closed in your travel month (e.g. Rohtang Pass, Nov–Apr) are skipped and flagged.

## Season, weekend and live pricing
Prices follow the calendar, not a flat average:
- **Season:** every destination has peak / shoulder / off months (built-in table for ~120 places, Holidify
  "best time to visit" read by the AI, climate fallback). Goa in July costs far less than in December.
- **Weekdays vs weekends:** Fri/Sat nights cost more (+30% at weekend-getaway distance from a metro), Friday
  departures and Sunday returns cost more on buses.
- **Holidays and festivals:** India's public holidays (via the `holidays` package) become long weekends
  (+25–30%); local events (Goa Christmas–New Year, Pushkar fair, Mysuru Dasara, Durga Puja…) spike further.
- **Live web prices:** real bus fares from booking sites (Google results via Serper), real flights with times
  from Cleartrip schedule pages, real hotels with nightly prices and guest ratings from Holidify.
- **Rentals:** scooty and 350cc bike day-rates advertised by rental shops in the destination town, never
  below 75% or above 180% of the calibrated model (shops advertise their cheapest bike).
- **Within two weeks** the live prices are used directly (plus weekend/holiday effects). **Further out**,
  today's live prices are scaled to the season of your dates.
- **Cheapest days strip:** 45 days of estimated trip cost by start date; tap a cheaper day to re-plan the
  whole trip (trains, weather and prices re-checked).

## Seasonal activities and weather
- Sea activities (water sports, boat/island trips) are skipped on the coasts in the monsoon (Jun–Sep);
  beaches stay, with a rough-sea note. Most north/central national-park core zones are skipped Jul–Sep
  (Kaziranga May–Oct); Rishikesh rafting Jul–Aug; Barapole rafting outside the monsoon.
- Snow points get a "no snow expected" note outside Dec–Mar; waterfalls get thin-flow (Mar–May) or
  full-flow safety notes.
- Days with likely rain (≥60% or ≥8 mm) get a **plan B**: which exposed stops to hold, covered swaps, and
  a snow version when the day's high is ≤4 °C.

## On the trip
- **Expense tracker:** log what you actually pay; real prices feed the learner so the next plan is closer.
- **Share:** WhatsApp, the phone share sheet, copy text, or "Add to calendar" (.ics with every stop).
- **Offline:** installed as an app, the last trips you opened stay readable without signal.

## Phone app and hosting
- **Install:** open the app on the phone → browser menu → *Install app* / *Add to Home screen*.
- **Online now (free, no account):** `powershell -ExecutionPolicy Bypass -File go-online.ps1` asks for a
  passcode (first time), starts the app and prints a `https://….trycloudflare.com` link. It works while the
  PC and that window are on; the link changes each run.
- **Permanent address (live):** https://travel-buddy-b3rx.onrender.com — Render free plan, Singapore,
  built from the public repo `netflix400094-alt/travel-buddy-app` (code only; keys live in Render's settings).
  Sleeps after 15 min idle (first visit then takes ~1 min). Learned data resets on each redeploy, starting
  again from `backend/seed` (rebuild it with `backend/make_seed.py`).
- **Update the online copy:** `git push public main`, then run `backend\.venv\Scripts\python.exe deploy_render.py`
  (it re-sends the keys from `.env` and starts a deploy; Render can't see pushes to a public repo by itself).

## Built-in safety logic
- **Daylight riding:** bike options only ride in daylight; long rides are marked "not advised".
- **Night arrivals:** a train reaching a small station at 1–4 AM waits for the first bus.
- **Overnight trains** book berths, never seats.
- **Altitude:** destinations above 2,800 m (Leh, Spiti) get a rest day on arrival.
- **Seasonal closures:** places a trusted note says are closed that month are skipped and flagged.
- **Pinned warnings:** first-party warnings (e.g. Bandipur's 9 PM–6 AM ban) are pinned in the travel notes.
- **No invented figures:** AI-written notes are dropped if they contain times or prices not found in the sources.

## Known limits
- Without `IRCTC_API_KEY`, train availability is only as fresh as erail's shared cache; classes nobody checked show "not checked". With it, ⚡ marks live IRCTC status.
- Bus, hotel and rental prices are what sites show today, then season-adjusted; cab/Rapido and food are calibrated models.
- Flights come from Cleartrip's schedule page (today's fares); exact fares for your date are on the booking links.
- Without an LLM key the agents use heuristics; tips and copy are plainer but everything works.

All amounts are estimates; always confirm on the booking links before paying.
