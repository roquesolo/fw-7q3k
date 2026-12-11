# Flight Watch: setup guide (about 25 minutes, $0)

Every other day, a free GitHub server checks round-trip fares from DFW to
**Taipei, Cebu and Shanghai** in **Premium Economy, Business and First**.
It checks three time windows: the next 30 days, July 2027 and Christmas 2027.
Deals go to your phone as push alerts and to your **Flight Watch app**, which
looks the same on your iPhone, MacBook Pro and Mac Studio.

## What the alerts mean
- 🚨 SUPER HIGH ALERT: under $2,000
- 🔔 Alert: under $2,300
- 👀 Heads up: under $2,500
- ⭐ EVA Air
- 🛫 Every Sunday you get a short "still working" summary of the best prices seen

The same price lines apply to every cabin. A $2,400 First Class fare still
sends a 👀 alert, even if Premium Economy is $2,000.

## Your rules (it enforces these for you)
- **Airline-direct prices only.** If a deal is only sold through a reseller
  (Expedia, Gotogate and similar), it's ignored.
- **One ticket, one total round-trip price.** No split tickets and no separate one-ways.
- **Stops:** at most 2 each way.
  - 1 stop: the layover can be up to 6 hours.
  - 2 stops: each layover can be up to 4 hours.
  - A longer single layover is only accepted if the price is under $800.
- **Taipei deals** are flagged "Taipei only." You'd book Cebu or Shanghai separately from TPE.
- **No cookies or browser tracking.** Everything runs on GitHub's servers.

Do the setup on your Mac. It's much easier than on a phone.

---

## Step 1: Get the phone alerts app (ntfy)
1. On your iPhone, install **ntfy** from the App Store (free).
2. Tap **+** and subscribe to a long, hard-to-guess topic name, for example
   `roque-flights-8k2p9x4m`. Anyone who knows the name can read the alerts.
3. Write the name down and allow notifications.

## Step 2: Get a free SerpApi key
1. Go to **serpapi.com** and sign up for the **Free** plan (250 searches/month).
2. Open **Your Account → API Key** and copy the key.

## Step 3: Make a free GitHub account and repository
1. Go to **github.com** and sign up for the free plan. **Don't add a credit card.**
2. Click **+** (top right) → **New repository**. Give it a name that isn't obvious
   (for example `fw-8k2p`) and choose **Public**.
   - Public is required for the free dashboard app. Your keys are **not** public
     because they're stored as secrets in Step 4. The only public things are the
     code and the fare prices on the dashboard.
3. Click **uploading an existing file**.
4. Unzip `flight-watch.zip`, open the folder, and drag **everything** in it into the
   upload box: the `docs` folder, the `.github` folder and the files.
   - The `.github` folder is hidden on a Mac. In Finder, press **Cmd + Shift + .**
     (period) to show it.
5. Click **Commit changes**.

> If `.github` won't upload: click **Add file → Create new file**, name it
> `.github/workflows/flight-watch.yml`, paste in that file's contents from the
> zip, and click **Commit changes**.

## Step 4: Add your two secret keys
In the repository, go to **Settings → Secrets and variables → Actions → New repository secret**:
- `SERPAPI_KEY`: your key from Step 2
- `NTFY_TOPIC`: your topic name from Step 1

## Step 5: Turn on the dashboard app
1. Go to **Settings → Pages**.
2. Under "Build and deployment," set **Source: Deploy from a branch**,
   **Branch: main**, **Folder: /docs**, then click **Save**.
3. After a minute, the page shows your app's address, something like
   `https://YOURNAME.github.io/fw-8k2p/`. Save it.

## Step 6: Do a test run
1. Open the **Actions** tab and enable workflows if it asks.
2. Click **Flight Watch → Run workflow → Run workflow**.
3. After about a minute, a green check means it worked. Open your app's address
   and the prices will be there.

## Step 7: Put the app on every device
- **iPhone:** open the address in **Safari** → tap **Share** → **Add to Home Screen**.
- **MacBook Pro and Mac Studio:** open the address in **Safari** → **File → Add to Dock**.
  (Firefox can't do this, so use Safari for this one step.) It opens like a normal app.

All three show the same data. Every time the watcher runs, every device updates,
because they're all reading the same page. The app also refreshes itself every 10 minutes.

After this, it runs on its own every other day.

---

## Changing things later
Click `settings.json` on GitHub, then the pencil icon:
- `trip_length_days`: how long you stay (currently 14)
- `destinations`: add or swap cities (for example `"PEK": "Beijing"`)
- `windows`: update the dates each year
- `alerts`: your price lines
- `layover_rules`: the stop and layover limits
- `cabin_rotation`: which cabin each run checks. It's set to Premium Economy
  3 out of 6 runs, Business 2 out of 6 and First 1 out of 6, which keeps you
  inside the free 250 searches.

To check one cabin right away: **Actions → Flight Watch → Run workflow**,
pick the cabin and run it. Each run uses about 9–15 searches.

## Good to know
- Google Flights usually doesn't list fares more than about 11 months ahead,
  so Christmas 2027 may show "No fares listed yet" until around January.
- Few airlines sell true First Class from DFW to Asia, so First often comes up empty.
- If you go over 250 searches in a month, SerpApi stops answering until the next
  month. It doesn't charge you.
- If every search fails, GitHub emails you.
- Prices are for 1 adult, round trip, in USD, with taxes included.
