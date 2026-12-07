
import os, sqlite3, csv, json, uuid, tempfile, shutil, secrets
import base64, io, mimetypes
from pathlib import Path
from dotenv import load_dotenv
from authlib.integrations.flask_client import OAuth

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

from functools import wraps
from flask import Flask, g, render_template, request, redirect, url_for, session, jsonify, flash, abort
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)

app.config["MAX_CONTENT_LENGTH"] = 12 * 1024 * 1024
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax"
)

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()

GOOGLE_READY = bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)

oauth = OAuth(app)

if GOOGLE_READY:
    oauth.register(
        name="google",
        client_id=GOOGLE_CLIENT_ID,
        client_secret=GOOGLE_CLIENT_SECRET,
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email profile"}
    )

DB = os.path.join(os.path.dirname(__file__), "platform.db")

ROOMS = [
    "Living room", "Bedroom", "Kitchen",
    "Bathroom", "Dining room", "Study room"
]

PHOTO_STYLES = [
    "Modern", "Minimal", "Luxury", "Boho",
    "Classic", "Scandinavian", "Japandi",
    "Industrial", "Rustic"
]

STYLES = {
    "Modern": dict(
        c=("#d9d4cc", "#f4f2ee", "#b9a58c", "#8a6a4a", "#2f6f6a"),
        wall="Soft greige matte paint",
        ceiling="Simple flat false ceiling with cove lighting",
        floor="Large-format light oak-look tiles",
        wood="Warm walnut veneer with slim handles",
        light="Warm recessed spots and one pendant",
        desc="Calm neutrals, clean lines and one teal accent. Easy to live with and easy to update."
    ),
    "Minimal": dict(
        c=("#ecebe7", "#fafafa", "#d8d3c8", "#c9b79c", "#1f1f1f"),
        wall="Chalk-white paint, no pattern",
        ceiling="Plain POP ceiling, no cut-outs",
        floor="Pale ash laminate planks",
        wood="Handle-less light ash cabinetry",
        light="Concealed strip lights",
        desc="Almost nothing on show. Pale woods, white walls and plenty of open floor."
    ),
    "Luxury": dict(
        c=("#2c3a3a", "#ebe6da", "#a89f91", "#4a3426", "#c19a4b"),
        wall="Deep green-grey textured finish with fluted panels",
        ceiling="Layered gypsum ceiling with gold-edge profile",
        floor="Polished marble-look tiles",
        wood="Dark walnut with brass inlay",
        light="Chandelier, wall washers and brass sconces",
        desc="Dark walls, polished stone and brass details for a hotel-suite feel."
    ),
    "Boho": dict(
        c=("#e3cdb4", "#f3ece1", "#c6a27a", "#9a6b43", "#b4533c"),
        wall="Sandy plaster with a rust accent wall",
        ceiling="Exposed-look timber beams on plain ceiling",
        floor="Terracotta-toned tiles with woven rug zone",
        wood="Cane-front cabinets in natural teak",
        light="Rattan pendants and string lights",
        desc="Layered textures, cane and rattan, earthy clay and rust tones."
    ),
    "Classic": dict(
        c=("#cfd8d6", "#f6f4ef", "#8f8576", "#5c4332", "#8a2f3a"),
        wall="Pale sage paint with wainscot panelling",
        ceiling="Ornate cornice with ceiling rose",
        floor="Herringbone wood-look flooring",
        wood="Raised-panel cabinetry in stained mahogany",
        light="Crystal-style pendant and table lamps",
        desc="Panelled walls, cornices and herringbone floors with a wine-red accent."
    ),
}


# ==========================================
# DATABASE CONNECTION
# ==========================================

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_):
    d = g.pop("db", None)
    if d:
        d.close()


def init_db():
    con = sqlite3.connect(DB)

    con.executescript("""
    CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY,
        name TEXT,
        email TEXT UNIQUE,
        pw TEXT
    );

    CREATE TABLE IF NOT EXISTS combinations(
        id INTEGER PRIMARY KEY,
        name TEXT,
        room TEXT,
        style TEXT,
        description TEXT,
        wall TEXT,
        ceiling TEXT,
        flooring TEXT,
        woodwork TEXT,
        furniture TEXT,
        lighting TEXT,
        c_wall TEXT,
        c_ceiling TEXT,
        c_floor TEXT,
        c_wood TEXT,
        c_accent TEXT
    );

    CREATE TABLE IF NOT EXISTS actions(
        user_id INTEGER,
        combo_id INTEGER,
        kind TEXT,
        PRIMARY KEY(user_id, combo_id, kind)
    );
    """)

    con.execute("""
        CREATE TABLE IF NOT EXISTS google_accounts(
            subject TEXT PRIMARY KEY,
            user_id INTEGER UNIQUE NOT NULL REFERENCES users(id)
        )
    """)

    if not con.execute("SELECT 1 FROM combinations").fetchone():

        furn = {
            "Living room": "Three-seater sofa, accent chair, low coffee table",
            "Bedroom": "Queen bed with upholstered headboard, bedside tables",
            "Kitchen": "Modular base and wall units, island or breakfast counter",
            "Bathroom": "Wall-hung vanity, framed mirror, walk-in shower"
        }

        adj = {
            "Modern": "Elegance",
            "Minimal": "Haven",
            "Luxury": "Suite",
            "Boho": "Retreat",
            "Classic": "Heritage"
        }

        for room in ROOMS[:4]:
            for style, s in STYLES.items():

                cw, cc, cf, ck, ca = s["c"]

                con.execute("""
                    INSERT INTO combinations(
                        name, room, style, description,
                        wall, ceiling, flooring, woodwork,
                        furniture, lighting, c_wall,
                        c_ceiling, c_floor, c_wood, c_accent
                    )
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """, (
                    f"{style} {adj[style]} {room.split()[0]}",
                    room, style, s["desc"], s["wall"],
                    s["ceiling"], s["floor"], s["wood"],
                    furn[room], s["light"], cw, cc, cf, ck, ca
                ))

    if "image_path" not in [
        r[1] for r in con.execute("PRAGMA table_info(combinations)")
    ]:
        con.execute("ALTER TABLE combinations ADD COLUMN image_path TEXT")

    con.execute("""
        CREATE TABLE IF NOT EXISTS catalogue(
            id INTEGER PRIMARY KEY,
            name TEXT,
            category TEXT,
            image_path TEXT
        )
    """)

    with open(
        os.path.join(app.static_folder, "images", "image_metadata.csv"),
        encoding="utf-8"
    ) as f:
        records = list(csv.DictReader(f))

    for r in records:
        con.execute(
            "INSERT OR REPLACE INTO catalogue VALUES(?,?,?,?)",
            (
                int(r["image_id"]),
                r["name"],
                r["category"],
                "images/" + r["image_path"]
            )
        )

    labels = [
        ("Living room", "Luxury"),
        ("Living room", "Scandinavian"),
        ("Living room", "Classic"),
        ("Living room", "Japandi"),
        ("Living room", "Industrial"),
        ("Bedroom", "Luxury"),
        ("Bedroom", "Minimal"),
        ("Bedroom", "Boho"),
        ("Bedroom", "Modern"),
        ("Bedroom", "Classic"),
        ("Kitchen", "Modern"),
        ("Kitchen", "Scandinavian"),
        ("Kitchen", "Luxury"),
        ("Kitchen", "Modern"),
        ("Dining room", "Luxury"),
        ("Dining room", "Rustic"),
        ("Study room", "Minimal"),
        ("Study room", "Modern"),
        ("Bathroom", "Luxury"),
        ("Bathroom", "Modern")
    ]

    for r, (room, style) in zip(
        [r for r in records if r["category"] == "rooms"],
        labels
    ):

        path = "images/" + r["image_path"]

        if not con.execute(
            "SELECT 1 FROM combinations WHERE image_path=?",
            (path,)
        ).fetchone():

            palette = STYLES.get(style, STYLES["Modern"])["c"]

            con.execute("""
                INSERT INTO combinations(
                    name, room, style, description,
                    wall, ceiling, flooring, woodwork,
                    furniture, lighting, c_wall, c_ceiling,
                    c_floor, c_wood, c_accent, image_path
                )
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (
                r["name"],
                room,
                style,
                "AI-generated design reference. Exact materials are not verified.",
                *(["Explore matching materials in the catalogue."] * 6),
                *palette,
                path
            ))

    with open(
        os.path.join(os.path.dirname(__file__), "room_specs.json"),
        encoding="utf-8"
    ) as f:

        for path, design in json.load(f).items():

            specs = design["specs"]

            con.execute("""
                UPDATE combinations
                SET name=?, description=?, wall=?, ceiling=?,
                    flooring=?, woodwork=?, furniture=?, lighting=?
                WHERE image_path=?
            """, (
                design["title"],
                design["description"],
                *[
                    x["material"] + " — " + x["finish"]
                    for x in specs[:4]
                ],
                specs[4]["name"],
                specs[5]["name"],
                path
            ))

    con.executescript("""
        CREATE TABLE IF NOT EXISTS item_actions(
            user_id INTEGER,
            item_type TEXT,
            item_id INTEGER,
            kind TEXT,
            PRIMARY KEY(user_id, item_type, item_id, kind)
        );

        CREATE TABLE IF NOT EXISTS generations(
            id INTEGER PRIMARY KEY,
            user_id INTEGER,
            name TEXT,
            image_path TEXT,
            prompt TEXT
        );
    """)

    con.commit()
    con.close()


# ==========================================
# LOGIN PROTECTION
# ==========================================

def login_required(f):

    @wraps(f)
    def w(*a, **k):

        if "uid" not in session:

            if request.path.startswith("/api/"):
                return jsonify(error="login"), 401

            return redirect(
                url_for("login", next=request.path)
            )

        return f(*a, **k)

    return w


def user_marks():

    if "uid" not in session:
        return {"save": set(), "like": set()}

    rows = db().execute(
        "SELECT combo_id, kind FROM actions WHERE user_id=?",
        (session["uid"],)
    ).fetchall()

    return {
        k: {
            r["combo_id"] for r in rows
            if r["kind"] == k
        }
        for k in ("save", "like")
    }


@app.context_processor
def inject():

    rows = db().execute(
        """
        SELECT item_type, item_id, kind
        FROM item_actions
        WHERE user_id=?
        """,
        (session.get("uid"),)
    ).fetchall()

    return dict(
        user_name=session.get("uname"),
        rooms=ROOMS,
        styles=PHOTO_STYLES,
        marks=user_marks(),
        item_marks={
            (r[0], r[1], r[2]) for r in rows
        }
    )


# ==========================================
# HOME PAGE
# ==========================================

@app.route("/")
def home():

    featured = db().execute("""
        SELECT * FROM combinations
        WHERE image_path IS NOT NULL
        AND room IN ('Bedroom','Living room')
        ORDER BY id LIMIT 4
    """).fetchall()

    return render_template(
        "home.html",
        featured=featured
    )


# ==========================================
# PRIVACY POLICY - NEW ROUTE
# ==========================================

@app.route("/privacy")
def privacy():
    return render_template("privacy.html")


# ==========================================
# READY-MADE COMBINATIONS
# ==========================================

@app.route("/combinations")
def combinations():

    room = request.args.get("room", "")
    style = request.args.get("style", "")

    q = "SELECT * FROM combinations WHERE image_path IS NOT NULL"
    p = []

    if room in ROOMS:
        q += " AND room=?"
        p.append(room)

    if style in PHOTO_STYLES:
        q += " AND style=?"
        p.append(style)

    return render_template(
        "combinations.html",
        items=db().execute(q + " ORDER BY id", p).fetchall(),
        room=room,
        style=style
    )


@app.route("/combinations/<int:cid>")
def combo(cid):

    c = db().execute(
        "SELECT * FROM combinations WHERE id=?",
        (cid,)
    ).fetchone() or abort(404)

    more = db().execute("""
        SELECT * FROM combinations
        WHERE room=? AND id!=?
        AND image_path IS NOT NULL
        LIMIT 3
    """, (c["room"], cid)).fetchall()

    with open(
        os.path.join(os.path.dirname(__file__), "room_specs.json"),
        encoding="utf-8"
    ) as f:

        specs = json.load(f).get(
            c["image_path"], {}
        ).get("specs", [])

    return render_template(
        "detail.html",
        c=c,
        more=more,
        specs=specs
    )


@app.route("/api/combinations")
def api_list():

    return jsonify([
        dict(r)
        for r in db().execute("SELECT * FROM combinations")
    ])


@app.route("/api/combinations/<int:cid>/<kind>", methods=["POST"])
@login_required
def api_toggle(cid, kind):

    if kind not in ("save", "like"):
        abort(404)

    if not db().execute(
        "SELECT 1 FROM combinations WHERE id=?",
        (cid,)
    ).fetchone():
        abort(404)

    d = db()
    u = session["uid"]

    if d.execute("""
        SELECT 1 FROM actions
        WHERE user_id=? AND combo_id=? AND kind=?
    """, (u, cid, kind)).fetchone():

        d.execute("""
            DELETE FROM actions
            WHERE user_id=? AND combo_id=? AND kind=?
        """, (u, cid, kind))

        on = False

    else:

        d.execute(
            "INSERT INTO actions VALUES(?,?,?)",
            (u, cid, kind)
        )

        on = True

    d.commit()

    return jsonify(on=on)


# ==========================================
# MY SPACE
# ==========================================

@app.route("/my-space")
@login_required
def my_space():

    def rows(k):

        return db().execute("""
            SELECT c.*
            FROM combinations c
            JOIN actions a ON a.combo_id=c.id
            WHERE a.user_id=? AND a.kind=?
        """, (session["uid"], k)).fetchall()

    def items(kind, typ):

        table = "catalogue" if typ == "catalogue" else "generations"

        return db().execute(f"""
            SELECT c.*
            FROM {table} c
            JOIN item_actions a ON a.item_id=c.id
            WHERE a.user_id=?
            AND a.kind=?
            AND a.item_type=?
        """, (session["uid"], kind, typ)).fetchall()

    return render_template(
        "myspace.html",
        saved=rows("save"),
        liked=rows("like"),
        item_groups=[
            (k, t, items(k, t))
            for k in ("save", "like")
            for t in ("catalogue", "generation")
        ],
        generated=db().execute("""
            SELECT * FROM generations
            WHERE user_id=?
            ORDER BY id DESC
        """, (session["uid"],)).fetchall()
    )


# ==========================================
# MATERIALS AND DECOR
# ==========================================

@app.route("/materials")
@app.route("/decor")
def catalogue():

    categories = (
        ["decor"]
        if request.path == "/decor"
        else ["walls", "woodwork", "flooring", "ceilings"]
    )

    selected = request.args.get("category", "")

    if selected in categories:
        categories = [selected]

    items = db().execute(
        "SELECT * FROM catalogue WHERE category IN ("
        + ",".join("?" for _ in categories)
        + ") ORDER BY id",
        categories
    ).fetchall()

    return render_template(
        "catalogue.html",
        items=items,
        decor=request.path == "/decor",
        selected=selected
    )


@app.route("/item/<int:cid>")
def item_detail(cid):

    item = db().execute("""
        SELECT * FROM catalogue
        WHERE id=? AND category!='rooms'
    """, (cid,)).fetchone() or abort(404)

    with open(
        os.path.join(app.root_path, "item_specs.json"),
        encoding="utf-8"
    ) as f:

        spec = json.load(f)[str(cid)]

    return render_template(
        "item.html",
        item=item,
        spec=spec
    )


@app.route("/api/items/<typ>/<int:cid>/<kind>", methods=["POST"])
@login_required
def item_toggle(typ, cid, kind):

    if kind not in ("like", "save"):
        abort(404)

    if typ not in ("catalogue", "generation"):
        abort(404)

    d = db()
    u = session["uid"]

    if typ == "catalogue":

        exists = d.execute("""
            SELECT 1 FROM catalogue
            WHERE id=? AND category!='rooms'
        """, (cid,)).fetchone()

    else:

        exists = d.execute("""
            SELECT 1 FROM generations
            WHERE id=? AND user_id=?
        """, (cid, u)).fetchone()

    if not exists:
        abort(404)

    args = (u, typ, cid, kind)

    on = not d.execute("""
        SELECT 1 FROM item_actions
        WHERE user_id=? AND item_type=?
        AND item_id=? AND kind=?
    """, args).fetchone()

    if on:

        d.execute(
            "INSERT INTO item_actions VALUES(?,?,?,?)",
            args
        )

    else:

        d.execute("""
            DELETE FROM item_actions
            WHERE user_id=? AND item_type=?
            AND item_id=? AND kind=?
        """, args)

    d.commit()

    return jsonify(on=on)


# ==========================================
# OPENROUTER AI IMAGE GENERATION
# ==========================================

def openrouter_generate(prompt, items, source, dest):

    import requests
    from PIL import Image

    key = os.getenv("OPENROUTER_API_KEY", "").strip()

    if not key:
        raise ValueError(
            "Set OPENROUTER_API_KEY in the server environment or .env first."
        )

    content = [
        {"type": "text", "text": prompt}
    ]

    root = Path(app.static_folder).resolve()

    paths = []

    for item in items:

        path = (root / item["image_path"]).resolve()

        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError(
                "A selected material image is missing."
            )

        paths.append(path)

    if source:
        paths.append(Path(source))

    for path in paths:

        mime = mimetypes.guess_type(str(path))[0] or "image/jpeg"

        encoded = base64.b64encode(
            path.read_bytes()
        ).decode("ascii")

        content.append({
            "type": "image_url",
            "image_url": {
                "url": f"data:{mime};base64,{encoded}"
            }
        })

    payload = {
        "model": os.getenv(
            "OPENROUTER_IMAGE_MODEL",
            "google/gemini-nano-banana-2.1"
        ),
        "messages": [
            {
                "role": "user",
                "content": content
            }
        ],
        "modalities": ["image", "text"],

        "max_tokens": 4096,

        "image_config": {
            "aspect_ratio": "16:9",
            "image_size": "1K"
        },

        "stream": False
    }

    try:

        response = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json"
            },
            json=payload,
            timeout=(15, 180)
        )

    except requests.RequestException:

        raise ValueError(
            "AI connection failed or timed out. "
            "Check OpenRouter Activity before retrying; "
            "a request may have been charged."
        ) from None

    if response.status_code != 200:

        try:
            error_data = response.json()
            error_message = error_data.get("error", {}).get(
                "message", "No detailed message available"
            )
        except (ValueError, AttributeError):
            error_message = "Unable to read API error details."

        app.logger.warning(
            "OpenRouter HTTP status %s | Error: %s",
            response.status_code,
            str(error_message).replace(key, "[REDACTED]")[:1000]
        )

        errors = {
            401: "Invalid OpenRouter API key.",
            402: "Insufficient credits or API key spending limit reached.",
            429: "AI service rate limit reached. Try again later."
        }

        raise ValueError(
            errors.get(
                response.status_code,
                "OpenRouter generation failed. Check Activity before retrying."
            )
        )

    data = response.json()

    cost = (data.get("usage") or {}).get("cost")

    app.logger.warning(
        "OpenRouter generation cost (USD): %s",
        cost
    )

    try:

        url = data["choices"][0]["message"]["images"][0]["image_url"]["url"]

        if not url.startswith("data:image/") or ";base64," not in url:
            raise ValueError("Unexpected image format")

        raw = base64.b64decode(
            url.split(",", 1)[1],
            validate=True
        )

        with Image.open(io.BytesIO(raw)) as im:
            im.convert("RGB").save(dest, quality=92)

    except (KeyError, IndexError, TypeError, ValueError, OSError):

        raise ValueError(
            "No usable image returned. "
            "Check OpenRouter Activity before retrying."
        ) from None

# ==========================================
# AI ROOM VISUALISER
# ==========================================

@app.route("/visualiser", methods=["GET", "POST"])
def visualiser():

    cats = ["walls", "woodwork", "flooring", "ceilings"]

    groups = {
        c: db().execute(
            "SELECT * FROM catalogue WHERE category=? ORDER BY id",
            (c,)
        ).fetchall()
        for c in cats
    }

    defaults = {}
    result = None
    error = None
    prompt = ""

    room = request.form.get("room", "Living room")
    extra = request.form.get("extra", "")

    if request.args.get("combo", type=int):

        c = db().execute(
            "SELECT * FROM combinations WHERE id=?",
            (request.args.get("combo", type=int),)
        ).fetchone()

        if c:

            room = c["room"]

            with open(
                os.path.join(app.root_path, "room_specs.json"),
                encoding="utf-8"
            ) as f:

                defaults = {
                    x["category"]: x["id"]
                    for x in json.load(f).get(
                        c["image_path"], {}
                    ).get("specs", [])
                    if x.get("category") in cats
                }

    if request.method == "POST":

        if "uid" not in session:

            return redirect(
                url_for("login", next="/visualiser")
            )

        # Only authorized Google users can generate images.
        if not session.get("google_email"):
            flash(
                "Please sign in with Google to generate AI images."
            )
            return redirect(url_for("login"))

        # Maximum five successful recorded generations per user.

        count = db().execute(
            "SELECT COUNT(*) FROM generations WHERE user_id=?",
            (session["uid"],)
        ).fetchone()[0]

        if count >= 5:

            flash("You have reached your AI generation limit.")

            return redirect(url_for("visualiser"))

        room = request.form.get("room", "")
        extra = request.form.get("extra", "")[:1500]

        selected = []
        items = []

        for cat in cats:

            cid = request.form.get(cat, type=int)

            defaults[cat] = cid

            item = next(
                (x for x in groups[cat] if x["id"] == cid),
                None
            )

            if item:

                selected.append(cat + ": " + item["name"])
                items.append(item)

        if len(selected) != 4 or room not in ROOMS:

            error = (
                "Select one item from each category and a room type."
            )

        else:

            prompt = (
                "Generate ONE photorealistic architectural interior of a "
                + room
                + ". Apply the four reference images in order: "
                + "; ".join(
                    f"Image {i}: {name}"
                    for i, name in enumerate(selected, 1)
                )
                + ". Preserve the selected wall texture, wood grain, "
                  "flooring finish and ceiling geometry. "
                  "All four materials must be clearly visible; "
                  "do not substitute unrelated finishes. "
                  "Additional preferences "
                  "(only if compatible with the selected materials): "
                + extra
                + ". Realistic lighting, proportions and perspective. "
                  "No text or collage."
            )

            try:

                from PIL import Image, ImageOps

                upload = request.files.get("photo")
                source = None

                backend = os.getenv(
                    "ROOMWRIGHT_AI_BACKEND",
                    "openrouter"
                ).strip().lower()

                with tempfile.TemporaryDirectory() as tmp:

                    if upload and upload.filename:

                        try:

                            with Image.open(upload.stream) as im:

                                im = ImageOps.exif_transpose(im)

                                im.thumbnail((1024, 1024))

                                source = os.path.join(
                                    tmp, "room.jpg"
                                )

                                im.convert("RGB").save(source)

                        except (
                            OSError,
                            ValueError,
                            Image.DecompressionBombError
                        ):

                            raise ValueError(
                                "Upload a valid room photograph."
                            ) from None

                        if backend == "openrouter":

                            prompt += (
                                " Image 5 is the existing room to redesign. "
                                "Preserve its layout, windows, doors and "
                                "camera viewpoint while applying "
                                "the four selected finishes."
                            )

                    path = "generated/" + uuid.uuid4().hex + ".jpg"

                    dest = os.path.join(
                        app.static_folder, path
                    )

                    os.makedirs(
                        os.path.dirname(dest),
                        exist_ok=True
                    )

                    if backend == "openrouter":

                        openrouter_generate(
                            prompt, items, source, dest
                        )

                    elif backend == "colab":

                        endpoint = os.getenv(
                            "ROOMWRIGHT_AI_URL", ""
                        ).strip()

                        token = os.getenv(
                            "ROOMWRIGHT_AI_TOKEN", ""
                        )

                        if not endpoint or not token:

                            raise ValueError(
                                "Configure the Colab AI service first."
                            )

                        from gradio_client import Client, handle_file

                        client = Client(
                            endpoint,
                            auth=("roomwright", token),
                            verbose=False
                        )

                        output = client.predict(
                            prompt,
                            handle_file(source) if source else None,
                            api_name="/generate"
                        )

                        with Image.open(output) as im:

                            im.convert("RGB").save(
                                dest, quality=92
                            )

                    else:

                        raise ValueError(
                            "Unknown AI backend. Use openrouter or colab."
                        )

                cur = db().execute("""
                    INSERT INTO generations(
                        user_id, name, image_path, prompt
                    )
                    VALUES(?,?,?,?)
                """, (
                    session["uid"],
                    room + " concept",
                    path,
                    prompt
                ))

                db().commit()

                result = db().execute(
                    "SELECT * FROM generations WHERE id=?",
                    (cur.lastrowid,)
                ).fetchone()

            except ValueError as e:

                error = str(e)

            except Exception:

                app.logger.exception("AI generation failed")

                error = (
                    "Generation failed. Check the server log "
                    "and OpenRouter Activity before retrying."
                )

    return render_template(
        "visualiser.html",
        groups=groups,
        defaults=defaults,
        result=result,
        error=error,
        prompt=prompt,
        room=room,
        extra=extra
    )


# ==========================================
# USER REGISTRATION
# ==========================================

@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        n = request.form["name"].strip()
        e = request.form["email"].strip().lower()
        p = request.form["password"]

        if not (n and e and len(p) >= 6):

            flash(
                "Enter your name, email and a password "
                "of at least 6 characters."
            )

            return render_template(
                "auth.html",
                mode="register"
            )

        try:

            cur = db().execute("""
                INSERT INTO users(name, email, pw)
                VALUES(?,?,?)
            """, (
                n,
                e,
                generate_password_hash(p)
            ))

            db().commit()

        except sqlite3.IntegrityError:

            flash(
                "That email already has an account. Log in instead."
            )

            return render_template(
                "auth.html",
                mode="register"
            )

        session.clear()

        session.update(
            uid=cur.lastrowid,
            uname=n
        )

        return redirect(url_for("combinations"))

    return render_template(
        "auth.html",
        mode="register"
    )


# ==========================================
# NORMAL LOGIN
# ==========================================

@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        u = db().execute(
            "SELECT * FROM users WHERE email=?",
            (request.form["email"].strip().lower(),)
        ).fetchone()

        if u and u["pw"] and check_password_hash(
            u["pw"],
            request.form["password"]
        ):

            session.clear()

            session.update(
                uid=u["id"],
                uname=u["name"]
            )

            nxt = request.args.get("next", "")

            return redirect(
                nxt
                if nxt.startswith("/") and not nxt.startswith("//")
                else url_for("combinations")
            )

        flash("Email or password is incorrect.")

    return render_template(
        "auth.html",
        mode="login"
    )


# ==========================================
# GOOGLE OAUTH LOGIN
# ==========================================

@app.route("/auth/google")
def google_login():

    if not GOOGLE_READY:

        flash(
            "Google sign-in is not configured. See GOOGLE_SIGNIN.md."
        )

        return redirect(url_for("login"))

    return oauth.google.authorize_redirect(
        os.getenv(
            "GOOGLE_REDIRECT_URI",
            "http://127.0.0.1:5000/auth/google/callback"
        ).strip()
    )


@app.route("/auth/google/callback")
def google_callback():

    if not GOOGLE_READY:
        return redirect(url_for("login"))

    try:

        token = oauth.google.authorize_access_token()

        info = token.get("userinfo") or {}

        subject = info.get("sub")

        email = str(
            info.get("email", "")
        ).strip().lower()

        if (
            not subject
            or not email
            or info.get("email_verified") is not True
        ):

            raise ValueError(
                "Verified Google identity required"
            )

        d = db()

        d.execute("BEGIN IMMEDIATE")

        u = d.execute("""
            SELECT users.*
            FROM users
            JOIN google_accounts
            ON users.id=google_accounts.user_id
            WHERE subject=?
        """, (subject,)).fetchone()

        if not u:

            u = d.execute(
                "SELECT * FROM users WHERE email=?",
                (email,)
            ).fetchone()

            if u:

                if not (
                    email.endswith("@gmail.com")
                    or info.get("hd")
                ):

                    d.rollback()

                    flash(
                        "For this email, sign in with your existing "
                        "password before linking Google. "
                        "Automatic recovery is unavailable."
                    )

                    return redirect(url_for("login"))

                if d.execute(
                    "SELECT 1 FROM google_accounts WHERE user_id=?",
                    (u["id"],)
                ).fetchone():

                    raise ValueError(
                        "Account already linked"
                    )

                uid = u["id"]

            else:

                uid = d.execute("""
                    INSERT INTO users(name, email, pw)
                    VALUES(?,?,?)
                """, (
                    info.get("name") or email,
                    email,
                    generate_password_hash(
                        secrets.token_urlsafe(48)
                    )
                )).lastrowid

            d.execute(
                "INSERT INTO google_accounts VALUES(?,?)",
                (subject, uid)
            )

            u = d.execute(
                "SELECT * FROM users WHERE id=?",
                (uid,)
            ).fetchone()

        d.commit()

        session.clear()

        session.update(
            uid=u["id"],
            uname=u["name"],
            google_email=email
        )

        return redirect(url_for("combinations"))

    except Exception:

        db().rollback()

        app.logger.warning("Google sign-in failed")

        flash(
            "Google sign-in failed or was cancelled. Please try again."
        )

        return redirect(url_for("login"))


# ==========================================
# LOGOUT
# ==========================================

@app.route("/logout")
def logout():

    session.clear()

    return redirect(url_for("home"))


# ==========================================
# START APPLICATION
# ==========================================

init_db()

if __name__ == "__main__":
    app.run(debug=False)
