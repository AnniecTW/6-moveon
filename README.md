# MoveOn (INFO 490 - Project 1)

MoveOn is a student marketplace for buying, selling, giving away, and reusing
dorm and apartment items. It helps students find affordable secondhand goods
from other students during move-in and move-out seasons.

Features include searchable listings, seller and buyer profiles, messaging,
move-in bundles, personal charts, currency conversion, summary reports and
CSV/JSON downloads. The application uses Django templates, plain CSS and
JavaScript modules. See [Frontend architecture](docs/frontend-architecture.md)
for implementation details.

## Setup

The project uses Python 3.12 across development environments.

### Prerequisites
* Git installed and configured
* Python 3.12 (via Conda or native Python)
* Node.js is optional (JavaScript syntax checks only).

---

### Getting Started

#### 1. Clone the Repository
```bash
git clone https://github.com/AnniecTW/6-moveon.git
cd 6-moveon
```

#### 2. Create and Activate Virtual Environment

* **Option A: Using Conda (Recommended)**
  ```bash
  conda create -n moveon-env python=3.12 -y
  conda activate moveon-env
  ```

* **Option B: Using Native Python `venv`**
  ```bash
  # macOS / Linux
  python3.12 -m venv .venv
  source .venv/bin/activate

  # Windows (Command Prompt / PowerShell)
  python -m venv .venv
  .venv\Scripts\activate
  ```

#### 3. Install Dependencies
```bash
pip install -r requirements.txt
```

#### 4. Configure Environment Variables
On a new installation, copy `.env.example` to `.env`. Keep an existing `.env`:

```bash
# macOS / Linux
cp .env.example .env

# Windows PowerShell
Copy-Item .env.example .env
```

Set a private `SECRET_KEY` and choose the working database path in `.env`.
For a new installation:

```env
SECRET_KEY=your-local-secret-key
DATABASE_PATH=data/local.sqlite3
```

Existing users should keep their original database path; do not move or replace
the database to match this example. When `DATABASE_PATH` is unset, the current
default remains `data/db.sqlite3`. Creating a directory or selecting a path does
not back up a database. Keep `.env` private and untracked; see the
[Environment and database setup guide](docs/setup.md) for key generation and environment details.

#### 5. AI Features (setup, demo data, and how to use them)

**Model downloads.** No model weights are committed; they download to the Hugging Face cache (`~/.cache/huggingface/`) on first use.

| Model | Used for | Access | Size |
|---|---|---|---|
| `meta-llama/Llama-3.2-3B-Instruct` | Natural-language listing search (main AI feature) | Gated: accept the Llama 3.2 license on Hugging Face, create a read token, and set `HF_TOKEN=hf_...` in `.env` | ~6 GB |
| `sentence-transformers/all-MiniLM-L6-v2` | Listing search retrieval and item-type suggestions | Public, no token | ~90 MB |

The first AI search loads both MiniLM and Llama. The earlier 8 s warm-search measurement was on an Apple M-series laptop with the old 40-listing prompt; performance for the current pipeline and CPU-only Windows needs fresh measurement. A CUDA GPU is used automatically if available. Optional Gemini features (bundle tiers, photo autofill) use `GEMINI_API_KEY` and fall back without it. Uploaded images are checked with Cloud Vision SafeSearch when `GOOGLE_VISION_API_KEY` is set. Do not commit `.env`, tokens, or model weights. See [the search evaluation notes](docs/search-optimization.md).

**Demo data.** A newly migrated database has no listings, so AI search has nothing to rank. To load the 40-listing demo catalogue into a separate database:

```bash
export DATABASE_PATH=data/demo.sqlite3      # PowerShell: $env:DATABASE_PATH="data/demo.sqlite3"
python manage.py migrate
python manage.py sync_pricing_taxonomy      # item types for pricing suggestions
python manage.py seed_search_catalog        # loads the 40 listings
python manage.py runserver
```

Running `seed_search_catalog` again adds no duplicates. Keep the same `DATABASE_PATH` set when starting the server.

**Using AI search (no login needed).**
1. Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/) or `/listings/`.
2. Turn on the **AI natural-language search** switch next to the search box.
3. Type a request such as `I need to heat up food quickly` or `comfortable seating for when friends visit`, then press Enter.
4. AI-ranked listings appear as cards. If Llama fails, the page labels semantic search matches. If no candidate passes the relevance check (try `snowboard for winter break`), the page shows an empty state.

You can also open a search directly: `/listings/?search_mode=ai&q=I+need+to+heat+up+food+quickly`.

**Using pricing suggestions (campus login needed).**
1. Sign up at `/account/` with an `@illinois.edu` address. In development, the verification code is printed in the `runserver` console.
2. Open `/listings/new/` and type a title such as `Mini fridge for dorm room`.
3. Suggested item types with price guides appear under the title. Select one, then accept, edit, or ignore the suggested price.

#### 6. Frontend Assets
No frontend installation or build step is required. The browse page uses the
CSS and JavaScript files under `static/css/marketplace/` and `static/js/`.

#### 7. Prepare the Working Database & Start the Dev Server

Run from the repository root with the Python environment activated. Create only
the parent directory needed by your chosen database path (`data/` in the new-install example):

```powershell
New-Item -ItemType Directory -Force data | Out-Null
```

On macOS/Linux, use `mkdir -p data`. For first setup or required migration updates:

```bash
python manage.py migrate --settings=moveon.settings.development
python manage.py runserver 127.0.0.1:8000 --settings=moveon.settings.development
```

`migrate` initializes or updates the selected database; it does not automatically
back it up or populate demonstration data. For an initialized, up-to-date database,
run only `runserver`. Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/).
See the [Environment and database setup guide](docs/setup.md) for existing databases,
mock preview, backups, production configuration and optional manual checks.

### Optional Google Sign-In

Configure `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in the target environment,
and register callback URLs matching the actual host and port. The local setup
above uses `http://127.0.0.1:8000/accounts/google/login/callback/`; the production
callback is `https://moveonmarketplace.pythonanywhere.com/accounts/google/login/callback/`.

## Current access rules

| Feature | Permission |
| --- | --- |
| Browse, active listing details, legacy browse layouts, `/api/listings/demo/` HTML documentation | Public |
| `/api/listings/` | The single public business data API; active listing fields, filters and pagination are preserved |
| `/account/` signup/login, verification, password reset, Google login/callback | Public entry; state, CSRF and method requirements still apply; Google connection requires an authenticated campus account |
| `/charts/`, profile pages, chart data/specifications/PNGs | Authenticated campus access; charts always read the current user's activity |
| Messaging, listing creation/edit/preview/publish, image upload, bundles | Authenticated campus access plus seller/buyer/participant/object ownership checks |
| `/reports/`, `/reports/listings.csv`, `/reports/listings.json`, `/api/listings/converted/` | Authenticated campus access; report filters, summaries and downloads are preserved |
| `/admin/` | Django's existing administrator authorization |

Campus access requires an active account, an `@illinois.edu` address and completed
email-code verification. `User.email_verified` and `email_verified_at` are the
authority; allauth's EmailAddress record mirrors that proof, and changing its
Verified checkbox in Admin does not grant campus access.

Private JSON APIs, specifications and uploads return 401 for anonymous requests
or 403 for authenticated users lacking access. Suspended/inactive accounts lose
their recognized session and receive 401. Private HTML and PNG GET/HEAD requests
redirect to `/account/?next=...`. Protected navigation, report links and currency
controls are hidden without campus access; anonymous browsing/search/filtering
continues with USD prices. **Message Seller** appears only for users with campus
access and is hidden on their own listings.

## Coursework and Evaluation Files

Files the app doesn't need are kept in two Git tags:

| Tag | Use it for |
| --- | --- |
| [`coursework-final`](https://github.com/AnniecTW/6-moveon/tree/coursework-final) | Original coursework and pricing research |
| [`evaluation-tools`](https://github.com/AnniecTW/6-moveon/tree/evaluation-tools) | AI evaluation commands, test data and saved results |

To open the coursework in a separate folder without changing your current code:

```bash
git fetch origin --tags
git worktree add ../moveon-coursework coursework-final
```

See [Reproducing the Evaluation](README_AI.md#reproducing-the-evaluation) to set up
and run the evaluation tools, and the [A5 authentication change log](docs/authentication-history.md)
for the reasons behind the current login design.
