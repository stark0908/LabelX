# Auto Annotation Project — Complete Technical Guide

> This document explains **everything** about this project from scratch.  
> Read it top to bottom once. After that, any file in the codebase will make sense.

---

## Table of Contents

1. [What is this project?](#1-what-is-this-project)
2. [The Big Picture — How It All Works](#2-the-big-picture--how-it-all-works)
3. [Why Do We Need 4 Terminals?](#3-why-do-we-need-4-terminals)
4. [Technology Stack — Why Each Tool?](#4-technology-stack--why-each-tool)
5. [Project Structure — Every File Explained](#5-project-structure--every-file-explained)
6. [Core Design Pattern — The Provider Interface](#6-core-design-pattern--the-provider-interface)
7. [Module Deep Dives](#7-module-deep-dives)
8. [Complete Data Flow — Life of a Video](#8-complete-data-flow--life-of-a-video)
9. [The Database — Tables and Relationships](#9-the-database--tables-and-relationships)
10. [Why GPU / What Happens Without It?](#10-why-gpu--what-happens-without-it)
11. [How to Extend / Upgrade the Project](#11-how-to-extend--upgrade-the-project)
12. [Quick Reference Table](#12-quick-reference-table)

---

## 1. What is this project?

**Auto Annotation** is an **active learning pipeline** for annotating video data. It works in 5 phases:

| Phase | What happens | Who does it |
|-------|-------------|------------|
| **1 — Process** | Extract frames from video, generate EfficientNet-B4 embeddings, index in FAISS | Worker (background) |
| **2 — Sample** | Use Farthest Point Sampling (FPS) on the embeddings to pick the ~10% most visually diverse frames | Worker (background) |
| **3 — Annotate** | You manually draw bounding boxes only on those sampled frames | You, in the UI |
| **4 — Train** | Export annotations to YOLO format, fine-tune YOLOv8-nano on your labels | Worker (background) |
| **5 — Auto-Annotate** | Run the trained YOLOv8 model on ALL frames, save boxes with confidence scores | Worker (background) |

After Phase 5, you switch the UI to **Review Mode** and use a confidence threshold slider to surface only the frames where the model was uncertain. You correct those frames, and the dataset is complete.

**Why is this better than annotating everything by hand?**

A 10-minute video at 5-second intervals = 120 frames. If you annotate all 120 manually, that takes hours. With this pipeline:
- You annotate ~12–20 diverse frames (Phase 3)
- The model annotates the remaining ~100 automatically (Phase 5)
- You review only the uncertain ones (Phase 5 review), maybe 20–30 frames
- Total manual work: 30–40 frames instead of 120

That is the core value. **You annotate smart, the model handles the rest.**

---

## 2. The Big Picture — How It All Works

### Phase 1: Process (Upload → Embed → Index)

```
YOU (Browser at localhost:8000)
         │
         │  HTTP request: "Upload this video"
         ▼
┌─────────────────────┐
│     FastAPI App      │  ← Terminal 2
│   (main.py)         │
│                     │
│  1. Save file       │
│  2. DB: create row  │
│  3. Enqueue job     │──────────────────────────────────┐
│  4. Return job_id   │                                  │
└─────────────────────┘                                  │
         │                                               │
         │  Response: {job_id, video_id}                 ▼
YOU poll GET /jobs/{job_id}              ┌──────────────────────────┐
every 3 seconds                         │  Redis Queue              │  ← Terminal 1 (Docker)
                                        │  (message broker)         │
                                        │  "Process video X"        │
                                        └──────────────┬────────────┘
                                                       │
                                                       ▼
                                        ┌──────────────────────────┐
                                        │    RQ Worker              │  ← Terminal 3
                                        │  (workers/worker.py)     │
                                        │                          │
                                        │ FFmpeg -progress pipe:1  │← Real-time progress bar
                                        │ Save JPEGs to disk       │
                                        │ Save frame records → DB  │← PostgreSQL
                                        │ EfficientNet-B4 embed    │← GPU/CPU
                                        │ Save embeddings → DB     │
                                        │ Add to FAISS index       │
                                        │ Status = "done"          │
                                        └──────────────────────────┘
```

### Phases 2–5: Active Learning (all triggered from the UI)

```
UI BUTTON: "Select Diverse Frames (FPS)"
  → POST /api/videos/{id}/sample
  → Worker: run_sampling_task
      Load all embeddings from DB
      Farthest Point Sampling → select 10% most diverse frame IDs
      UPDATE frames SET is_sampled=TRUE for selected IDs
      → Frame strip now shows highlighted "Sampled" subset

YOU ANNOTATE sampled frames in the canvas UI
  → POST /api/frames/{id}/annotations (source='manual')

UI BUTTON: "Train YOLOv8 on Annotations"
  → POST /api/videos/{id}/train
  → Worker: train_yolo_task
      Export annotations → YOLO dataset format (images/ + labels/)
      yolo = YOLO('yolov8n.pt')  ← nano, fastest
      yolo.train(data=yaml, epochs=50, imgsz=640)
      checkpoints/yolo_<video_id>/best.pt saved
      UPDATE videos SET yolo_model_path='...' WHERE id=...

UI BUTTON: "Auto-Annotate All Frames"
  → POST /api/videos/{id}/auto-annotate?min_confidence=0.25
  → Worker: auto_annotate_task
      Load YOLO model from yolo_model_path
      For each frame:
        results = model.predict(frame_image)
        INSERT annotations with source='auto', confidence=model_score
      → 500 frames annotated in ~2 minutes

UI REVIEW MODE (confidence slider < 0.50)
  → GET /api/videos/{id}/frames?max_confidence=0.50
  → Show only uncertain frames in strip
  → For each: review boxes, confirm good ones (C key), fix bad ones, delete wrong ones
```

**The key insight**: FastAPI and the Worker are **separate processes**. FastAPI immediately returns a response to the browser and puts heavy work (frame extraction, ML inference, YOLO training) into a queue. The Worker picks it up and does the heavy lifting in the background. This way the website never freezes.

---

## 3. Why Do We Need 4 Terminals?

Each terminal runs a **completely independent process**.

### Terminal 1 — Docker (Infrastructure)
```bash
docker-compose up
```
Runs: **PostgreSQL** + **Redis** in Docker containers.

- **PostgreSQL**: the database. Without it, nothing can save or load any data. Every video, frame, embedding, annotation, and YOLO model path goes here.
- **Redis**: the message broker. How FastAPI talks to the Worker. FastAPI puts a job message into Redis, the Worker reads it. Without Redis, jobs can never be queued — the upload button crashes.

Why Docker? Easiest way to run Postgres and Redis locally without manual installation and configuration.

### Terminal 2 — FastAPI Server
```bash
cd "/home/Stark/Auto Annotation"
conda activate autoanno
uvicorn main:app --reload --port 8000
```
Runs: The web server. Serves the HTML/CSS/JS UI AND handles all API requests.

- Serves the web page at `http://localhost:8000`
- Every UI action (upload, list videos, save annotation, trigger sampling, trigger training) is an HTTP request here
- Creates the video record in the database when you upload
- Enqueues the processing job to Redis
- Serves frame images when the UI needs to display them
- The new routes (`/sample`, `/train`, `/auto-annotate`) live here

`--reload`: auto-restarts when you change a Python file. For development only.

### Terminal 3 — RQ Worker
```bash
cd "/home/Stark/Auto Annotation"
conda activate autoanno
python workers/worker.py
```
Runs: A background worker that continuously watches Redis for jobs.

- **Watch this terminal** — all progress bars appear here:
  - `[Extract] FFmpeg frames: 67%|████████ | 94/140 [00:08<00:04]`
  - `[FPS] Selecting diverse frames: 100%|████| 49/49`
  - `[Training] YOLOv8 epoch 1/50 ... GPU_mem  box_loss  cls_loss`
  - `[AutoAnnotate] Frames: 100%|████| 500/500`
- Without the worker, all jobs stay stuck in "pending" forever
- Completely independent — restart it without restarting the API

**Why separate from FastAPI?**
ML inference (EfficientNet-B4), YOLO training, and frame-by-frame auto-annotation can each take minutes. If FastAPI did this work, every web request would time out. By offloading to a worker, FastAPI stays snappy and just says "queued!" instantly.

### (One-time setup) — DB Init + Migration
```bash
# First time ever:
python db/init_db.py

# After adding active learning (run once to add new columns):
python db/migrate_v2.py
```

---

## 4. Technology Stack — Why Each Tool?

### FastAPI
Python web framework, async (non-blocking). Handles multiple requests simultaneously. Auto-generates API docs at `/docs`. Automatic request validation via Pydantic.

### PostgreSQL
Powerful relational database. SQLite cannot handle concurrent writes from both FastAPI and the Worker. PostgreSQL handles multiple simultaneous connections safely. Data is relational (videos → frames → annotations) so SQL is perfect.

### Redis + RQ
Redis = fast in-memory key-value store. RQ = "Redis Queue", uses Redis as a message broker. RQ is simpler than Celery, reliable, and perfect for this scale. A separate worker process is clean, restartable, and isolated from the web server.

### FFmpeg (with `-progress pipe:1`)
Industry-standard video processing tool. Faster than OpenCV for video decoding, supports all codecs. Now uses `-progress pipe:1` to stream real-time `frame=N fps=X` stats to stdout, which are parsed into a live tqdm progress bar. OpenCV is used as a fallback if FFmpeg is not installed (also has tqdm).

### EfficientNet-B4
State-of-the-art CNN from Google, pretrained on ImageNet. B4 specifically: 1792-dimensional embedding (very expressive), good speed-accuracy balance. Used in Phase 1 to create visual fingerprints for every frame. These fingerprints are what Farthest Point Sampling uses to select diverse frames.

### Farthest Point Sampling (FPS)
A deterministic algorithm for selecting maximally diverse points from a set. Given N embeddings, FPS:
1. Pick any starting frame
2. Compute distance from all remaining frames to the nearest already-selected frame
3. Select the frame with the maximum "nearest-selected distance"
4. Repeat until K frames are selected

This guarantees that rare/unusual frames are always included in the training set. K-means would average them away. FPS does not.

### YOLOv8-nano (`ultralytics`)
Real-time object detector. The "nano" variant is the smallest and fastest — designed for this kind of few-shot fine-tuning on CPU or a modest GPU. We use it for:
- Phase 4: fine-tuning on your hand-annotated frames (50 epochs, ~10 min on CPU)
- Phase 5: inference on all frames (~0.2 seconds per frame on CPU)

The trained weights are saved as `checkpoints/yolo_<video_id>/best.pt`.

### FAISS
Facebook AI Similarity Search. Used in Phase 1 for building the embedding index so FPS can work on the vector space. FlatL2 = exact brute-force search. Easily upgradeable to IndexIVFFlat for 100k+ frames.

### tqdm
Progress bar library. Every long-running loop in this project now has tqdm:
- FFmpeg frame extraction (via pipe parsing)
- OpenCV fallback frame reading
- Disk-save of frames
- FPS iteration
- YOLO auto-annotation per frame

### asyncpg
PostgreSQL driver for Python that is async (non-blocking). psycopg2 is synchronous and would block FastAPI while waiting for DB responses. asyncpg lets FastAPI handle other requests while the database is working.

---

## 5. Project Structure — Every File Explained

```
Auto Annotation/
│
├── main.py                    ← App entrypoint. Starts FastAPI, connects DB, serves UI
├── config.py                  ← ALL settings in one place (reads .env file)
├── dependencies.py            ← Wires providers together. ONLY file to change when swapping
│
├── providers/                 ← THE MODULAR LAYER
│   ├── base.py                ← Abstract interfaces (contracts) for all providers
│   │                            Now also defines: VideoRecord.yolo_model_path,
│   │                            FrameRecord.is_sampled, and new abstract methods:
│   │                            get_embeddings_for_fps(), mark_frames_sampled(),
│   │                            get_sampled_frames(), get_annotated_frames(),
│   │                            get_unique_labels(), save_auto_annotation(),
│   │                            get_frames_below_confidence()
│   ├── db/
│   │   └── postgres.py        ← PostgreSQL implementation of BaseDBProvider
│   │                            All new methods implemented using asyncpg
│   ├── embedder/
│   │   ├── efficientnet_b4.py ← EfficientNet-B4 inference (generates embeddings)
│   │   └── train_ssl.py       ← SimCLR self-supervised fine-tuning script
│   ├── frame_extractor/
│   │   ├── ffmpeg_video.py    ← Extract frames using FFmpeg with -progress pipe:1
│   │   │                        Real-time tqdm progress bar via stdout parsing
│   │   │                        ffprobe used to determine expected frame count
│   │   └── image_folder.py    ← Read frames from a folder of images
│   └── vector_store/
│       └── faiss_flat.py      ← FAISS FlatL2 index for similarity search
│
├── services/
│   ├── annotation_service.py  ← Phase 1 orchestration (save→embed→index), now with tqdm
│   ├── sampling_service.py    ← Phase 2: Farthest Point Sampling on frame embeddings
│   ├── training_service.py    ← Phase 4: YOLO dataset export + YOLOv8-nano fine-tuning
│   └── auto_annotate_service.py ← Phase 5: YOLO inference on all frames, save to DB
│
├── workers/
│   ├── tasks.py               ← RQ task functions (4 total):
│   │                            process_video_task  (Phase 1)
│   │                            run_sampling_task   (Phase 2)
│   │                            train_yolo_task     (Phase 4)
│   │                            auto_annotate_task  (Phase 5)
│   └── worker.py              ← Starts the RQ worker process
│
├── api/
│   ├── videos.py              ← Routes: upload, list, get, frames (with filters),
│   │                            + /sample, /train, /auto-annotate (new)
│   ├── annotations.py         ← Routes: get/save/delete bounding boxes + serve images
│   └── jobs.py                ← Routes: check job status
│
├── models/
│   ├── video.py               ← Pydantic schemas — VideoResponse now includes yolo_model_path
│   └── annotation.py          ← Pydantic schemas for frame/annotation requests/responses
│
├── db/
│   ├── schema.sql             ← SQL to create all base tables (videos, frames, embeddings, annotations)
│   ├── init_db.py             ← Script to run schema.sql on your database (run once)
│   ├── migrate_v2.sql         ← Adds: frames.is_sampled, videos.yolo_model_path, idx_frames_sampled
│   └── migrate_v2.py          ← Script to run migrate_v2.sql safely (idempotent)
│
├── ui/
│   ├── index.html             ← Single HTML page with phase bar, filter tabs, confidence slider
│   ├── style.css              ← All visual styling including new phase/filter/slider CSS
│   └── app.js                 ← All interactivity: Upload, Videos, Phase, Annotate modules
│
├── data/
│   └── frames/                ← Extracted frame JPEGs stored here (auto-created)
│       └── <video_id>/
│           ├── 000000.jpg
│           └── ...
│
├── checkpoints/               ← ML model weights (auto-created)
│   ├── efficientnet_b4.pth    ← Fine-tuned SSL model weights (optional)
│   ├── faiss.index            ← FAISS index saved to disk
│   ├── faiss.ids              ← Mapping: FAISS position → frame UUID
│   └── yolo_<video_id>/       ← Per-video YOLOv8 checkpoints (created after training)
│       ├── best.pt            ← Best epoch weights (used for auto-annotation)
│       └── last.pt            ← Last epoch weights
│
├── docker-compose.yml         ← Defines Postgres + Redis containers
├── requirements.txt           ← All Python packages (now includes ultralytics, pyyaml)
└── .env                       ← Your local settings (DB URL, paths, etc.)
```

---

## 6. Core Design Pattern — The Provider Interface

This is the **most important concept** in the project.

### The Problem

Right now we use EfficientNet-B4 for embeddings, FAISS FlatL2 for search, PostgreSQL for storage, FFmpeg for frames, YOLOv8-nano for detection.

Later you might want your HyperSL model for embeddings, FAISS HNSW for faster search, etc.

Without a design pattern, changing one of these would require editing many files and risk breaking everything.

### The Solution: Abstract Base Classes

`providers/base.py` defines **contracts** (interfaces). A contract says:
"I do not care HOW you do it. I just need you to give me THIS function that takes THESE inputs and returns THESE outputs."

```python
class BaseEmbedder(ABC):
    @abstractmethod
    def embed(self, images: list[np.ndarray]) -> np.ndarray:
        ...  # "I promise to do this, I just will not say how"
```

`EfficientNetB4Embedder` is a **concrete implementation** that fulfills this contract using PyTorch.

Tomorrow, you make `HyperSLEmbedder` that fulfills the same contract using your SSL model.

**To swap**: Change **one line** in `dependencies.py`:
```python
# Before:
return EfficientNetB4Embedder(checkpoint_path=...)

# After:
return HyperSLEmbedder(checkpoint_path=...)
```

Zero other files change. The worker, the API, the service — none of them know or care which embedder you are using. They only talk to `BaseEmbedder`.

### Dependency Injection

`dependencies.py` is a factory. FastAPI and the worker ask it: "Give me an embedder." It creates and returns one.

```python
@lru_cache(maxsize=1)          # create only once, reuse forever
def get_embedder() -> BaseEmbedder:
    return EfficientNetB4Embedder(...)   # swap here only
```

`@lru_cache(maxsize=1)` means the model is loaded from disk **once** (expensive ~3 seconds) and then reused for every subsequent call (free, instant).

---

## 7. Module Deep Dives

### 7.1 `config.py`

Centralized configuration. Every setting in the entire project comes from here.

```python
class Settings(BaseSettings):
    database_url: str = "postgresql://..."   # Where PostgreSQL is
    redis_url: str = "redis://..."           # Where Redis is
    frame_output_dir: Path = Path("data/frames")  # Where to save JPEGs
    frame_interval_sec: float = 5.0          # Default: 1 frame per 5 seconds
    ssl_checkpoint: Path = Path("checkpoints/efficientnet_b4.pth")
    ssl_embedding_dim: int = 1792            # EfficientNet-B4 output size
    faiss_index_path: Path = Path("checkpoints/faiss.index")
```

`BaseSettings` from pydantic-settings automatically reads from:
1. `.env` file first
2. Environment variables second
3. Default values in the code last

`settings.ensure_dirs()` is called at import time. Creates required directories so the app never crashes with "directory not found".

The bottom of config.py:
```python
settings = Settings()    # ONE instance, shared by all modules
```
Every file that does `from config import settings` gets the **same** object.

---

### 7.2 `dependencies.py`

Wires all providers together. The ONLY file you edit when swapping components.

```python
@lru_cache(maxsize=1)
def get_embedder() -> BaseEmbedder:
    return EfficientNetB4Embedder(checkpoint_path=str(settings.ssl_checkpoint))
```

`get_frame_extractor(source_path)` auto-selects the right extractor:
```python
def get_frame_extractor(source_path: str) -> BaseFrameExtractor:
    if folder_ext.supports(source_path):    # directory? → ImageFolderExtractor
        return folder_ext
    if video_ext.supports(source_path):     # video file? → FFmpegVideoExtractor
        return video_ext
```

`get_db()` returns the shared DB connection pool created in main.py at startup.

---

### 7.3 `providers/base.py`

Defines the contracts that all providers must follow.

#### Data Transfer Objects (DTOs)

Simple data containers that carry data between parts of the system:

```python
@dataclass
class Frame:
    frame_index: int          # 0, 1, 2, 3, ...
    file_path: str            # "data/frames/<video_id>/000000.jpg"
    image: np.ndarray         # Actual pixel data (H x W x 3, uint8, RGB)
    timestamp_sec: float      # 0.0, 5.0, 10.0, ... seconds into the video
    width: int                # e.g., 1920
    height: int               # e.g., 1080
```

```python
@dataclass
class VideoRecord:
    id: str
    name: str
    source_path: str
    input_type: str           # 'video' | 'image_sequence'
    status: str               # pending → processing → done | failed
    interval_sec: float
    frame_count: Optional[int] = None
    error_msg: Optional[str] = None
    yolo_model_path: Optional[str] = None   # ← set after Phase 4 training
```

`yolo_model_path` is the key signal the UI uses to know the model exists and Phase 4 is done.

```python
@dataclass
class FrameRecord:
    id: str
    video_id: str
    frame_index: int
    timestamp_sec: Optional[float]
    file_path: str
    width: int
    height: int
    is_sampled: bool = False   # ← set to TRUE during Phase 2 (FPS)
```

`is_sampled=True` means "this frame was selected by FPS and should be prioritized for manual annotation."

```python
@dataclass
class BBox:
    label: str          # "car", "person", "object"
    x: float            # Normalized [0,1] — x of top-left corner
    y: float            # Normalized [0,1] — y of top-left corner
    w: float            # Normalized [0,1] — width
    h: float            # Normalized [0,1] — height
    confidence: float   # 0.0–1.0
    source: str         # "manual" or "auto"
```

**Why normalized coordinates?** Frames can have different resolutions. `x=0.5, y=0.25` means "halfway across, quarter down" regardless of whether the image is 640×480 or 3840×2160. Denormalize in the UI by multiplying by canvas width/height.

#### New abstract methods added for active learning

```python
class BaseDBProvider(ABC):
    # Phase 2 — Sampling
    @abstractmethod
    async def get_embeddings_for_fps(self, video_id: str) -> list[tuple[str, np.ndarray]]:
        ...  # Returns [(frame_id, embedding_vector), ...] for ALL frames of this video

    @abstractmethod
    async def mark_frames_sampled(self, frame_ids: list[str]) -> None:
        ...  # UPDATE frames SET is_sampled=TRUE WHERE id IN (...)

    @abstractmethod
    async def get_sampled_frames(self, video_id: str) -> list[FrameRecord]:
        ...  # SELECT * FROM frames WHERE video_id=? AND is_sampled=TRUE

    # Phase 4 — Training
    @abstractmethod
    async def get_annotated_frames(self, video_id: str) -> list[FrameRecord]:
        ...  # Frames that have at least one manual annotation

    @abstractmethod
    async def get_unique_labels(self, video_id: str) -> list[str]:
        ...  # Distinct label strings used in this video's annotations

    # Phase 5 — Auto-Annotation
    @abstractmethod
    async def save_auto_annotation(self, frame_id, label, x, y, w, h, conf) -> str:
        ...  # INSERT INTO annotations (..., source='auto', confidence=conf)

    @abstractmethod
    async def get_frames_below_confidence(
        self, video_id: str, max_confidence: float
    ) -> list[FrameRecord]:
        ...  # Frames that have ANY auto-annotation box below this threshold
```

#### What `@abstractmethod` does

If a class inherits from `BaseFrameExtractor` but does NOT implement `extract()` and `supports()`, Python raises a `TypeError` at import time. This catches missing implementations immediately.

---

### 7.4 `providers/db/postgres.py`

All database operations using asyncpg.

#### Connection Pool

```python
async def connect(self):
    self._pool = await asyncpg.create_pool(dsn, min_size=2, max_size=10)
```

A connection pool maintains multiple open connections to PostgreSQL. Requests borrow a connection from the pool, use it, return it. Much faster than opening a new connection per request (each takes ~50ms).

`min_size=2`: always keep 2 connections ready.
`max_size=10`: at most 10 simultaneous connections.

#### Key Operations (original)

**`create_video()`**: Inserts a video row, uses `RETURNING` to get the auto-generated UUID without a second query.

**`save_frames()`**: Bulk insert ALL frames in ONE query using PostgreSQL `unnest`:
```sql
INSERT INTO frames (video_id, frame_index, ...)
SELECT $1, d.frame_index, ...
FROM unnest($2::int[], $3::float8[], ...) AS d(...)
RETURNING id
```
`unnest` takes Python lists and converts them directly to rows. 100 frames in ONE network round-trip instead of 100. Critical for performance.

**`save_embeddings()`**: Stores embeddings as raw bytes:
```python
def _pack_embedding(arr: np.ndarray) -> bytes:
    return arr.astype(np.float32).tobytes()
# 1792 floats × 4 bytes = ~7KB per frame
```
PostgreSQL stores bytes. FAISS handles the actual search. DB is just for persistence so FAISS can be rebuilt after a restart.

**`update_video_status()`**: Called at key moments:
- `"processing"` — worker picked up the job
- `"done"` — everything succeeded
- `"failed"` — something crashed (error message stored in `error_msg`)

#### New Operations for Active Learning

**`get_embeddings_for_fps(video_id)`**: Joins `frames` and `embeddings`, deserializes each stored byte blob back to a numpy float32 array:
```python
row["vector"]  # bytes from DB
→ np.frombuffer(row["vector"], dtype=np.float32)  # (1792,) array
```
Returns a list of `(frame_id, embedding)` tuples. The SamplingService passes these directly to the FPS algorithm.

**`mark_frames_sampled(frame_ids)`**: Bulk UPDATE using `unnest` for efficiency:
```sql
UPDATE frames SET is_sampled = TRUE
WHERE id = ANY($1::uuid[])
```

**`get_sampled_frames(video_id)`** / **`get_frames_below_confidence(video_id, threshold)`**: Used by the `/frames` API endpoint to power the filter tab system in the UI.

**`get_frames_below_confidence()`** uses a subquery:
```sql
SELECT DISTINCT f.*
FROM frames f
JOIN annotations a ON a.frame_id = f.id
WHERE f.video_id = $1
  AND a.source = 'auto'
  AND a.confidence < $2
ORDER BY f.frame_index
```
This finds every frame where AT LEAST ONE auto-annotation box falls below the confidence threshold.

**`update_video_yolo_path(video_id, model_path)`**: After training completes, stores the checkpoint path:
```sql
UPDATE videos SET yolo_model_path = $2 WHERE id = $1
```
This is what the UI checks to know whether Phase 4 is done.

---

### 7.5 `providers/frame_extractor/`

#### `ffmpeg_video.py` — FFmpeg with real-time progress

Previously, FFmpeg was called with `subprocess.run(..., capture_output=True)` — a "fire and wait" call with zero visible output. The terminal showed blank lines while FFmpeg silently extracted frames.

**New approach: `-progress pipe:1`**

```python
cmd = [
    "ffmpeg",
    "-i", source_path,
    "-vf", f"fps={fps}",
    "-q:v", "2",
    "-y",
    "-progress", "pipe:1",    # ← stream stats to stdout every ~0.5s
    "-nostats",                # ← suppress default stderr progress line
    "-loglevel", "error",      # ← only real errors on stderr
    out_pattern,
]
```

`-progress pipe:1` makes FFmpeg write a key=value block to stdout every 0.5 seconds:
```
frame=14
fps=12.50
bitrate=N/A
out_time=00:01:10
...
progress=continue
```

We open FFmpeg with `subprocess.Popen()` (non-blocking) instead of `subprocess.run()` (blocking), then read its stdout line by line:

```python
proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

last_frame = 0
for line in proc.stdout:           # iterates as FFmpeg writes
    if line.strip().startswith("frame="):
        current = int(line.split("=")[1])
        bar.update(current - last_frame)   # advance tqdm by delta
        last_frame = current
```

**Expected frame count (for accurate `total`)**: `ffprobe` is called first with `-show_entries format=duration` to get the video duration in seconds. `expected = int(duration / interval_sec)`. This gives tqdm an accurate `100%` target instead of showing `?`.

After FFmpeg finishes, the extracted JPEGs live in a `tempfile.TemporaryDirectory`. A second tqdm loop reads them into numpy arrays (this step is also shown):
```
[Extract] Loading frames: 100%|████| 140/140 [00:02, leave=False]
```
The `leave=False` on the loading bar makes it disappear after completion so the terminal stays clean.

#### `image_folder.py`

```python
image_files = sorted(folder.iterdir())   # alphabetical order
for idx, img_path in enumerate(image_files):
    img = cv2.imread(str(img_path))
    ...
    frames.append(Frame(frame_index=idx, timestamp_sec=None, ...))
```

`timestamp_sec=None` because image folders have no time information.

---

### 7.6 `providers/embedder/efficientnet_b4.py`

#### What is an embedding?

A list of 1792 numbers that represents the "visual meaning" of an image. Two similar-looking frames will have numerically close embeddings. Two different frames will have numerically distant embeddings. This is what makes Farthest Point Sampling and similarity search possible.

#### Removing the classification head

```python
model = models.efficientnet_b4(weights=...)
model.classifier = nn.Identity()   # Remove last layer
```

EfficientNet-B4 was trained to classify 1000 ImageNet categories. We remove the final layer and keep everything before it. That gives the 1792-dimensional feature vector — the essence of the image without forcing it into a specific category.

#### The transform pipeline

```python
transforms.Resize((380, 380)),     # EfficientNet-B4 expects 380×380
transforms.ToTensor(),             # [0-255] uint8 → [0.0-1.0] float
transforms.Normalize(              # Subtract mean, divide by std
    mean=[0.485, 0.456, 0.406],    # ImageNet channel means
    std=[0.229, 0.224, 0.225],     # ImageNet channel stds
)
```

Every pretrained model expects its input in a specific format. Getting this wrong produces garbage embeddings.

#### Batched inference

```python
def embed(self, images, batch_size=16):
    for i in range(0, len(images), batch_size):
        batch = images[i:i+batch_size]    # Take 16 at a time
        feats = self._model(batch)        # Forward pass on GPU/CPU
        all_feats.append(feats.cpu())     # Move result back to CPU RAM
```

16 at a time balances GPU memory usage vs. speed. All at once may OOM. One at a time is very slow.

#### L2 normalization

```python
norms = np.linalg.norm(feats_np, axis=1, keepdims=True)
return feats_np / norms
```

Each embedding is divided by its length, making all embeddings unit-length (length = 1.0). L2 distance on unit vectors equals cosine similarity, which is better for comparing visual features — and is what FPS uses to measure "how far apart" two frames are.

---

### 7.7 `providers/embedder/train_ssl.py`

Fine-tunes EfficientNet-B4 on YOUR data using SimCLR self-supervised learning.

**Why fine-tune?** The pretrained model knows cats, cars, and teapots. It has never seen your specific data. Fine-tuning on your extracted frames makes embeddings much more meaningful for your domain — and makes the FPS diversity selection more accurate.

**SimCLR**:
1. Take one frame
2. Create two different augmented versions (different crop, color jitter, grayscale)
3. Train model: these two should have similar embeddings (same source)
4. Train model: all other frames in the batch should have different embeddings

Model learns to group similar-looking things together, with zero manual labels.

**NT-Xent Loss**: For each image, the model must correctly identify which other embedding in the batch is its "pair." Gets it right = low loss = good update.

**Projection Head**: Small extra network added during training, then discarded:
```python
nn.Linear(1792, 512) → ReLU → nn.Linear(512, 128)
```
Training SimCLR in a compressed 128-dim space, then using the full 1792-dim for inference, works significantly better than training directly on 1792 dims.

**Output**: `checkpoints/efficientnet_b4.pth` containing the fine-tuned backbone weights.

---

### 7.8 `providers/vector_store/faiss_flat.py`

#### The ID map problem

FAISS stores vectors by integer position (0, 1, 2, ...) but our frame IDs are UUIDs ("ef71..."). We maintain a separate `id_map` list where `id_map[i]` = the frame UUID at position `i` in FAISS.

```python
def add(self, ids: list[str], embeddings: np.ndarray):
    self._index.add(embeddings)    # FAISS stores float vectors internally
    self._id_map.extend(ids)       # We separately map position → UUID

def search(self, query, top_k=5):
    distances, indices = self._index.search(query, k=top_k)
    # indices = [3, 17, 42] ← integer positions in FAISS
    return [(self._id_map[idx], dist) for idx, dist in zip(indices[0], distances[0])]
    # → [("uuid_frame_3", 0.12), ("uuid_frame_17", 0.34), ...]
```

**Persistence**:
```
checkpoints/faiss.index   ← FAISS binary format (float vectors)
checkpoints/faiss.ids     ← Plain text file, one UUID per line
```

On worker restart, both are loaded back so similarity search keeps working across restarts.

---

### 7.9 `services/annotation_service.py`

Orchestrates Phase 1. Uses providers via their interfaces, never directly.

```python
class AnnotationService:
    def __init__(self, db, embedder, vector_store):
        self._db = db            # BaseDBProvider
        self._embedder = embedder # BaseEmbedder
        self._vs = vector_store   # BaseVectorStore
```

**`process_video(video_id, frames)`** runs 4 steps:

**Step 2: Save JPEGs to disk** — now with tqdm:
```
[Service] Saving frames: 100%|████████| 140/140 [00:02<00:00, 68.3 frame/s]
```
```
data/frames/<video_id>/000000.jpg
data/frames/<video_id>/000001.jpg
```

**Step 2b**: Insert frame records into DB. Gets back list of UUIDs `["uuid1", "uuid2", ...]`

**Step 3**: Generate embeddings. `embedder.embed([image1, image2, ...])` → `np.array (N, 1792)`. Logged per batch.

**Step 4**: Save embeddings to DB (for persistence and FPS loading), add to FAISS (for search), save FAISS to disk. Update video status to `"done"`.

---

### 7.10 `services/sampling_service.py`

Implements Phase 2. Loaded from DB then runs in pure numpy — no GPU needed.

```python
class SamplingService:
    async def sample_video(self, video_id: str) -> list[str]:
        # Step 1: Load embeddings
        embedding_data = await self._db.get_embeddings_for_fps(video_id)
        # → [(frame_id_0, np.array(1792,)), (frame_id_1, ...), ...]

        # Determine K: 10% of N, minimum 50, maximum N
        N = len(embedding_data)
        K = max(50, int(N * 0.10))
        K = min(K, N)

        # Step 2: Run FPS
        selected_indices = self._fps(embeddings_matrix, K)

        # Step 3: Mark in DB
        await self._db.mark_frames_sampled(selected_frame_ids)
```

#### How FPS works (the algorithm detail)

```python
def _fps(self, points: np.ndarray, K: int) -> list[int]:
    N = len(points)
    selected = [0]                          # start with first point
    distances = np.full(N, np.inf)         # every point is infinitely far initially

    for _ in tqdm(range(K - 1), desc="[FPS] Selecting diverse frames"):
        last = points[selected[-1]]
        # Update distances: how far is each point from nearest selected?
        dist_to_last = np.linalg.norm(points - last, axis=1) ** 2
        distances = np.minimum(distances, dist_to_last)
        # Pick the point that is FARTHEST from all selected so far
        selected.append(int(np.argmax(distances)))

    return selected
```

The key invariant: `distances[i]` = distance from point `i` to its *nearest already-selected* point. The next selected point is always the one with the maximum such distance. This guarantees maximum coverage of the embedding space.

**Why this is better than random sampling**: If your video has 10 sunny-daylight frames and 2 rare night frames, random 10% sampling might miss the night frames entirely. FPS guarantees the night frames are selected (they are far from everything else in embedding space).

**Why not K-means**: K-means selects cluster *centroids* — the most average frames. FPS selects the most *extreme* frames. For annotation, extremes (rare cases) are far more valuable.

---

### 7.11 `services/training_service.py`

Implements Phase 4. Exports annotations to YOLO format then fine-tunes YOLOv8-nano.

#### Step 1: Export to YOLO format

YOLO expects this directory structure:
```
data/yolo_<video_id>/
  images/
    train/
      000000.jpg
      000001.jpg
  labels/
    train/
      000000.txt    ← one line per box: "class_idx cx cy w h"
      000001.txt
  dataset.yaml      ← class list and path config
```

`dataset.yaml`:
```yaml
path: /absolute/path/to/data/yolo_<video_id>
train: images/train
val: images/train   # same set; small dataset, no split

nc: 3
names: ['car', 'person', 'truck']
```

YOLO label format — one box per line, all values normalized [0,1], center-based:
```
0 0.375 0.375 0.25 0.25         ← class=0 (car), cx=0.375, cy=0.375, w=0.25, h=0.25
1 0.5   0.2   0.3  0.4          ← class=1 (person)
```

Note the coordinate conversion from our corner-based format:
```python
cx = x + w / 2    # center x
cy = y + h / 2    # center y
```

#### Step 2: Fine-tune YOLOv8-nano

```python
from ultralytics import YOLO

model = YOLO("yolov8n.pt")           # downloads ~6MB nano model
model.train(
    data=str(yaml_path),
    epochs=50,
    imgsz=640,
    batch=8,
    patience=10,                      # stop if no improvement for 10 epochs
    project=str(checkpoint_dir),
    name="train",
    verbose=True,                     # Ultralytics prints its own tqdm table
)
best_path = checkpoint_dir / "train" / "weights" / "best.pt"
```

Ultralytics handles its own training loop display. The worker terminal will show:
```
  Epoch    GPU_mem   box_loss   cls_loss   dfl_loss  Instances       Size
   1/50      2.14G    1.2341     0.9872     1.1235        12        640
   2/50      2.14G    1.1053     0.8741     1.0987         8        640
   ...
```

After training, the model path is saved to the database:
```python
await self._db.update_video_yolo_path(video_id, str(best_path))
```

---

### 7.12 `services/auto_annotate_service.py`

Implements Phase 5. Runs the trained model on every frame.

```python
class AutoAnnotateService:
    async def annotate(self, video_id: str, min_confidence: float = 0.25) -> dict:
        video = await self._db.get_video(video_id)
        model = YOLO(video.yolo_model_path)

        all_frames = await self._db.get_frames(video_id)

        saved_count = 0
        skip_count  = 0

        for frame in tqdm(all_frames, desc="[AutoAnnotate] Frames", unit="frame"):
            img = cv2.imread(frame.file_path)
            results = model.predict(img, verbose=False)

            for box in results[0].boxes:
                conf = float(box.conf)
                if conf < min_confidence:
                    skip_count += 1
                    continue

                cls_idx = int(box.cls)
                label   = model.names[cls_idx]
                x, y, w, h = ...  # convert from YOLO xyxy to our xywh normalized

                await self._db.save_auto_annotation(
                    frame.id, label, x, y, w, h, conf
                )
                saved_count += 1

        return {"saved": saved_count, "skipped_low_conf": skip_count}
```

The `min_confidence` filter (default 0.25) means very weak detections are discarded entirely. The confidence slider in the UI for *review* works differently — it filters which frames to *show you*, not which boxes to save.

---

### 7.13 `workers/tasks.py`

Defines the functions that the RQ worker runs for each job. Four tasks total.

#### `process_video_task` (Phase 1)

```python
def process_video_task(video_id: str) -> dict:
    async def _pipeline():
        db = PostgresProvider(settings.database_url)
        await db.connect()
        try:
            await db.update_video_status(video_id, "processing")
            video = await db.get_video(video_id)
            extractor = get_frame_extractor(video.source_path)
            frames = extractor.extract(video.source_path, video.interval_sec)
            service = AnnotationService(db, embedder, vector_store)
            await service.process_video(video_id, frames)
            return {"status": "done", "frame_count": len(frames)}
        finally:
            await db.disconnect()
    return asyncio.run(_pipeline())
```

#### `run_sampling_task` (Phase 2)

```python
def run_sampling_task(video_id: str) -> dict:
    async def _sampling():
        db = PostgresProvider(settings.database_url)
        service = SamplingService(db)
        await db.connect()
        try:
            selected_ids = await service.sample_video(video_id)
            return {"status": "done", "sampled_count": len(selected_ids)}
        finally:
            await db.disconnect()
    return asyncio.run(_sampling())
```

#### `train_yolo_task` (Phase 4)

```python
def train_yolo_task(video_id: str, epochs: int = 50, batch: int = 8) -> dict:
    async def _training():
        db = PostgresProvider(settings.database_url)
        service = TrainingService(db)
        await db.connect()
        try:
            model_path = await service.train(video_id, epochs=epochs, batch=batch)
            return {"status": "done", "model_path": model_path}
        finally:
            await db.disconnect()
    return asyncio.run(_training())
```

#### `auto_annotate_task` (Phase 5)

```python
def auto_annotate_task(video_id: str, min_confidence: float = 0.25) -> dict:
    async def _auto():
        db = PostgresProvider(settings.database_url)
        service = AutoAnnotateService(db)
        await db.connect()
        try:
            result = await service.annotate(video_id, min_confidence=min_confidence)
            return result
        finally:
            await db.disconnect()
    return asyncio.run(_auto())
```

**Why `asyncio.run()` in each?** The worker is a synchronous Python process. Our DB provider (asyncpg) is async. `asyncio.run()` creates a new event loop, runs the async code to completion, returns the result. Standard pattern for Python 3.10+.

**Why fresh DB connection per task?** FastAPI and the Worker are separate OS processes. They do not share memory. Each must create its own database connection pool.

---

### 7.14 `workers/worker.py`

```python
conn = Redis.from_url(settings.redis_url)
queues = [Queue("default", connection=conn)]
w = Worker(queues, connection=conn)
w.work()   # Infinite loop: wait → get job → run it → repeat
```

Internally when a job arrives:
1. Worker receives from Redis: `{"func": "workers.tasks.process_video_task", "args": ["video-uuid"]}`
2. Worker imports and calls `process_video_task("video-uuid")`
3. Function runs, returns result dict
4. Worker stores result back in Redis (so `/api/jobs/{id}` can fetch it)
5. Worker goes back to waiting

---

### 7.15 `api/videos.py` — Route Reference

All routes are prefixed with `/api/videos/`.

| Route | Method | Purpose |
|-------|--------|---------|
| `/upload-file` | POST | Accept browser file upload, save to disk, create DB record, enqueue Phase 1 job |
| `/upload-path` | POST | Register a path already on disk, create DB record, enqueue Phase 1 job |
| `/` | GET | List all videos with status, frame count, `yolo_model_path` |
| `/{id}` | GET | Get one video's full details |
| `/{id}/frames` | GET | Get frame records. Query params: `sampled_only=true`, `max_confidence=0.5` |
| `/{id}/sample` | POST | Enqueue Phase 2 (FPS sampling) job |
| `/{id}/train` | POST | Enqueue Phase 4 (YOLOv8 training) job. Query params: `epochs`, `batch` |
| `/{id}/auto-annotate` | POST | Enqueue Phase 5 (auto-annotation) job. Query param: `min_confidence` |

#### `GET /{id}/frames` — filter modes

```python
if max_confidence is not None:
    frames = await db.get_frames_below_confidence(video_id, max_confidence)
    # Review Mode: only frames where model was uncertain
elif sampled_only:
    frames = await db.get_sampled_frames(video_id)
    # Annotation Mode: only FPS-selected frames
else:
    frames = await db.get_frames(video_id)
    # Default: all frames
```

**`api/annotations.py`**:

| Route | Purpose |
|-------|---------|
| `GET /api/frames/{id}/image` | Read JPEG from disk, stream to browser |
| `GET /api/frames/{id}/annotations` | Return all bounding boxes for a frame |
| `POST /api/frames/{id}/annotations` | Save a new bounding box |
| `PUT /api/annotations/{id}` | Update an existing bounding box |
| `DELETE /api/annotations/{id}` | Delete a bounding box |

**`api/jobs.py`**:

| Route | Purpose |
|-------|---------|
| `GET /api/jobs/{job_id}` | Ask Redis for job status: queued/started/finished/failed + result/error |

---

### 7.16 `models/`

Pydantic schemas for request/response validation.

```python
class VideoResponse(BaseModel):
    id: str
    name: str
    source_path: str
    input_type: str
    status: str
    interval_sec: float
    frame_count: Optional[int] = None
    error_msg: Optional[str] = None
    yolo_model_path: Optional[str] = None   # ← None until Phase 4 completes
```

`yolo_model_path` being `None` vs. a real path is how the UI's Phase Manager determines which action button to show ("Train" vs. "Auto-Annotate").

```python
class BBoxRequest(BaseModel):
    label: str = "object"
    x: float = Field(..., ge=0.0, le=1.0)   # ge=>=0, le=<=1
    y: float = Field(..., ge=0.0, le=1.0)
    w: float = Field(..., ge=0.0, le=1.0)
    h: float = Field(..., ge=0.0, le=1.0)
```

When the browser sends `x=1.5`, FastAPI automatically returns `422 Unprocessable Entity`. No manual validation code needed.

---

### 7.17 `main.py`

```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    await db_provider.connect()    # Startup: connect to PostgreSQL
    yield                          # While running: handle requests
    await db_provider.disconnect() # Shutdown: close all connections
```

```python
app.mount("/static", StaticFiles(directory="ui"), name="static")
# /static/style.css → serves ui/style.css
# /static/app.js    → serves ui/app.js

@app.get("/")
async def serve_ui():
    return FileResponse("ui/index.html")
# Any request to / → serve the HTML page
```

This is why `http://localhost:8000` shows the UI.

---

### 7.18 `db/schema.sql` and `db/migrate_v2.sql`

#### Base schema — `db/schema.sql`

```sql
-- videos table
id           UUID PRIMARY KEY DEFAULT gen_random_uuid()
name         TEXT                -- "my_video.mp4"
source_path  TEXT                -- "/home/user/videos/my_video.mp4"
input_type   TEXT                -- 'video' or 'image_sequence'
status       TEXT DEFAULT 'pending'  -- pending → processing → done | failed
interval_sec FLOAT DEFAULT 5.0
frame_count  INT                 -- filled after done
error_msg    TEXT                -- filled after failed

-- frames table
id           UUID PRIMARY KEY
video_id     UUID REFERENCES videos(id) ON DELETE CASCADE
frame_index  INT
timestamp_sec FLOAT             -- NULL for image folders
file_path    TEXT
width, height INT

-- embeddings table
id           UUID PRIMARY KEY
frame_id     UUID REFERENCES frames(id) ON DELETE CASCADE
model_version TEXT              -- "efficientnet_b4_v1"
dim          INT                -- 1792
vector       BYTEA              -- raw float32 bytes (~7KB per frame)

-- annotations table
id           UUID PRIMARY KEY
frame_id     UUID REFERENCES frames(id) ON DELETE CASCADE
label        TEXT DEFAULT 'object'
x, y, w, h  FLOAT               -- normalized [0,1], corner-based
confidence   FLOAT DEFAULT 1.0
source       TEXT                -- 'manual' or 'auto'
```

#### Migration — `db/migrate_v2.sql`

```sql
-- Add active learning columns (idempotent — safe to run multiple times)
ALTER TABLE frames  ADD COLUMN IF NOT EXISTS is_sampled BOOLEAN DEFAULT FALSE;
ALTER TABLE videos  ADD COLUMN IF NOT EXISTS yolo_model_path TEXT;
CREATE INDEX IF NOT EXISTS idx_frames_sampled ON frames(video_id, is_sampled);
```

`IF NOT EXISTS` makes the migration safe to re-run. `idx_frames_sampled` makes fetching sampled frames for a specific video fast even with millions of rows.

---

### 7.19 `ui/` — The Three Frontend Files

#### `ui/index.html`

Single-page application. Three `<section>` elements (views) — JavaScript shows/hides them:
- `#view-upload` — Upload panel
- `#view-videos` — Video grid (shows phase label on each card)
- `#view-annotate` — Active learning workspace

The annotate view now has **4 stacked regions**:

1. **Phase Bar** (`#phase-bar`) — shows 5 phase steps with colored dots:
   - Grey dot = pending
   - Blue glowing dot = active/current phase
   - Green dot = done
   - Action button on the right changes based on current phase

2. **Frame panel** — left sidebar with:
   - Filter tabs: `All | Sampled | Review`
   - Confidence slider (visible only in Review tab)
   - Frame thumbnails (sampled frames show a small blue dot badge)

3. **Canvas panel** — center drawing area

4. **Properties panel** — right sidebar with box label editor and annotation list

#### `ui/style.css`

Pure CSS. CSS custom properties (variables) define the entire design system:
```css
:root {
    --bg: #0d0f12;         /* Main background */
    --accent: #3b82f6;     /* Blue — interactive, manual boxes */
    --success: #22c55e;    /* Green — done phase steps */
    --danger: #ef4444;     /* Red — errors */
    --warning: #f59e0b;    /* Orange/amber — confidence slider thumb */
    /* Note: auto-annotation boxes use #f97316 (orange), NOT --accent */
}
```

Key new CSS additions:
- `.phase-bar`, `.phase-step`, `.phase-step.done`, `.phase-step.active` — phase indicator
- `.filter-btn`, `.filter-btn.active` — three-way filter tabs
- `.conf-slider` — styled range input with orange thumb
- `.frame-thumb.sampled`, `.frame-sampled-badge` — sampled frame highlight
- `.annot-item.auto` — orange-tinted annotation list rows for auto boxes

#### `ui/app.js`

Organized into plain JavaScript modules:

**`API`** — HTTP helper functions for `GET`, `POST`, `PUT`, `DELETE`

**`Toast`** — Bottom-right notification system

**`Views`** — Navigation between three sections

**`Upload`** — File drop zone, upload, job polling (polls every 3s for up to 6 minutes)

**`Videos`** — Loads the video grid. Each card now shows `"Phase 4: Model Trained — Ready to Auto-Annotate"`. Click → calls `Annotate.loadVideo(video_object)`.

**`Phase`** — The new active learning manager:

```javascript
Phase.detect(video, sampledCount)
// → 1 if done but no samples
// → 2 if has sampled frames but no yolo_model_path
// → 4 if yolo_model_path is set
// → 5 if auto-annotation was triggered this session

Phase.render(video, sampledCount, currentPhase)
// → Highlights phase step dots
// → Renders correct action button:
//     Phase 1: "🎯 Select Diverse Frames (FPS)"
//     Phase 2: "🚀 Train YOLOv8 on Annotations" + hint text
//     Phase 4: confidence slider + "🤖 Auto-Annotate All Frames"
//     Phase 5: "✓ Auto-annotation complete — use Review mode..."

Phase._pollPhaseJob(jobId, label, onDone)
// Polls every 10 seconds (not 3s — training takes much longer)
// Calls onDone(result) when job status is 'finished'
```

**`Annotate`** — The canvas bounding box editor with all new state:

```javascript
// New state fields:
video: null,              // full video record (includes yolo_model_path)
currentPhase: 1,          // detected phase
currentFilter: 'all',     // 'all' | 'sampled' | 'review'
confidenceThreshold: 0.50,
allFrameCount: 0,         // total frames
sampledCount: 0,          // how many are is_sampled=TRUE

// loadVideo() now does 3 fetches:
//   1. GET /api/videos/{id}/frames           → allFrameCount
//   2. GET /api/videos/{id}/frames?sampled_only=true → sampledCount
//   Then detects phase and renders phase bar

// setFilter('review') calls:
//   GET /api/videos/{id}/frames?max_confidence=0.50
//   Shows only frames with uncertain auto-annotations in the strip
```

Canvas drawing: **auto boxes vs. manual boxes are visually distinct**:

```javascript
// Manual boxes: solid border, blue/green/purple palette
ctx.setLineDash([]);
ctx.strokeStyle = MANUAL_COLORS[i];

// Auto boxes: orange dashed border + confidence % in bottom corner
ctx.setLineDash([5, 3]);
ctx.strokeStyle = '#f97316';
ctx.fillText(`${conf}%`, x+4, y+h-5);  // e.g., "73%"
```

When an auto box is selected in the canvas, the Properties panel shows a **"✓ Confirm (mark manual)"** button. Clicking it (or pressing `C`) converts `source='auto'` to `source='manual'`, removes the dashed border, and marks the box as needing re-save.

Keyboard shortcuts:
- `D` → Draw tool
- `S` → Select tool
- `Delete` / `Backspace` → delete selected box
- `←` / `→` → previous/next frame
- `C` → confirm selected auto-annotation (promote to manual)

---

## 8. Complete Data Flow — Life of a Video

Every single step from "click upload" through all 5 phases:

```
═══════════════════════════════════════════════════
PHASE 1: PROCESS
═══════════════════════════════════════════════════

USER CLICKS "START PROCESSING"
  │
  │ POST /api/videos/upload-file (multipart: file + interval_sec=5.0)
  ▼
api/videos.py: upload_video_file()
  1. await file.read() → bytes
  2. Write to data/uploads/video.mp4
  3. await db.create_video("video.mp4", "data/uploads/...", "video", 5.0)
     → INSERT INTO videos ... RETURNING id, ..., yolo_model_path
     → VideoRecord(id="ef71...", status="pending", yolo_model_path=None)
  4. q.enqueue(process_video_task, "ef71...")
  5. return {job_id: "8d43...", video_id: "ef71..."}

UI: starts polling GET /api/jobs/8d43... every 3 seconds

WORKER picks up job from Redis:
  process_video_task("ef71...")

  await db.update_video_status("ef71...", "processing")
  video = await db.get_video("ef71...")

  extractor = FFmpegVideoExtractor()

  # ffprobe: video duration = 700 seconds → expected = 140 frames at 5s
  # FFmpeg starts, -progress pipe:1 streams to stdout
  # Worker terminal shows:
  [Extract] FFmpeg frames:  67%|████████| 94/140 [00:08<00:04, 11.2 frame/s]
  [Extract] ✓ 140 frames extracted

  await service.process_video("ef71...", frames)

    STEP 2: Save JPEGs
    [Service] Saving frames: 100%|████| 140/140 [00:02<00:00, 68.3 frame/s]
    data/frames/ef71.../000000.jpg ... 000139.jpg

    STEP 2b: DB insert (bulk via unnest)
    → ["uuid_f0", "uuid_f1", ..., "uuid_f139"]

    STEP 3: Embed (EfficientNet-B4, batch=16)
    [Embedder] Embedded 16/140 frames
    [Embedder] Embedded 32/140 frames
    ...
    → embeddings.shape = (140, 1792)

    STEP 4: Save embeddings + FAISS
    INSERT INTO embeddings: 140 rows, each ~7KB
    faiss_index.add(embeddings)   → 140 vectors
    faiss.write_index(...)        → checkpoints/faiss.index
    UPDATE videos SET status='done', frame_count=140

WORKER returns: {"status": "done", "frame_count": 140}

UI: job finished → Toast "Processing complete! 140 frames"

═══════════════════════════════════════════════════
PHASE 2: SAMPLE
═══════════════════════════════════════════════════

USER SEES PHASE BAR: "● Processed → ○ Sampled → ..."
USER CLICKS "🎯 Select Diverse Frames (FPS)"
  │
  │ POST /api/videos/ef71.../sample
  ▼
run_sampling_task("ef71...")

  [Sampling] Step 1/3 — Loading embeddings from DB...
  → 140 frames loaded | will select 14 (10.0%)

  [Sampling] Step 2/3 — Running Farthest Point Sampling...
  [FPS] Selecting diverse frames:  100%|████| 13/13 [00:00<00:00]

  [Sampling] Step 3/3 — Marking 14 frames as sampled in DB...
  → UPDATE frames SET is_sampled=TRUE WHERE id IN (14 UUIDs)
  [Sampling] ✓ Complete in 0.31s — 14 frames ready for annotation

UI: Phase bar advances → "Sampled" dot turns green
Frame strip automatically switches to "Sampled" tab → shows 14 frames
Each thumbnail has a small blue ● badge

═══════════════════════════════════════════════════
PHASE 3: ANNOTATE (manual, in the UI)
═══════════════════════════════════════════════════

USER ANNOTATES 14 sampled frames:
  For each frame:
    Click frame thumbnail → loads JPEG onto canvas
    Draw bounding boxes (mousedown → mousemove → mouseup)
    Type label in Properties panel
    Click "Save All"
      → POST /api/frames/{id}/annotations
         body: {label:"car", x:0.25, y:0.25, w:0.25, h:0.25, confidence:1.0, source:"manual"}
         INSERT INTO annotations (..., source='manual')

═══════════════════════════════════════════════════
PHASE 4: TRAIN
═══════════════════════════════════════════════════

USER CLICKS "🚀 Train YOLOv8 on Annotations"
  │
  │ POST /api/videos/ef71.../train?epochs=50&batch=8
  ▼
api validation:
  annotated = await db.get_annotated_frames("ef71...")  → 12 frames (2 had no boxes)
  labels    = await db.get_unique_labels("ef71...")      → ["car", "person", "truck"]
  q.enqueue(train_yolo_task, "ef71...", 50, 8)

WORKER: train_yolo_task("ef71...")

  [Training] Step 1/4 — Loading annotated frames from DB...
  → 12 annotated frames | 3 classes: ['car', 'person', 'truck']

  [Training] Step 2/4 — Exporting to YOLO dataset format...
  → data/yolo_ef71.../images/train/000000.jpg (copy)
  → data/yolo_ef71.../labels/train/000000.txt ("0 0.375 0.375 0.25 0.25")
  → data/yolo_ef71.../dataset.yaml

  [Training] Step 3/4 — Fine-tuning YOLOv8-nano...
  Downloading yolov8n.pt (~6MB, first time only)
    Epoch    GPU_mem  box_loss  cls_loss  dfl_loss  Instances  Size
    1/50      0.0G    1.2341    0.9872    1.1235       12       640
    2/50      0.0G    1.1053    0.8741    1.0987        8       640
    ...
    50/50     0.0G    0.3421    0.2134    0.8823       14       640
  [Training] ✓ Done in 8.4 min | checkpoint: checkpoints/yolo_ef71.../best.pt

  UPDATE videos SET yolo_model_path='checkpoints/yolo_ef71.../best.pt'

UI: video.yolo_model_path now set → Phase bar advances → "Trained" dot turns green
Action button changes to: confidence slider + "🤖 Auto-Annotate All Frames"

═══════════════════════════════════════════════════
PHASE 5: AUTO-ANNOTATE + REVIEW
═══════════════════════════════════════════════════

USER SETS confidence slider to 0.30
USER CLICKS "🤖 Auto-Annotate All Frames"
  │
  │ POST /api/videos/ef71.../auto-annotate?min_confidence=0.30
  ▼
auto_annotate_task("ef71...", min_confidence=0.30)

  [AutoAnnotate] Step 4/4 — Running inference...
  [AutoAnnotate] Frames: 100%|████| 140/140 [02:14<00:00, annots=387, skip=43]
  [AutoAnnotate] ✓ Done in 134.1s | 387 auto-annotations created | 43 skipped (<0.30)

UI: "Auto-annotation complete" message appears
Frame strip switches to Review tab showing only uncertain frames:
  GET /api/videos/ef71.../frames?max_confidence=0.50

USER REVIEWS uncertain frames:
  For each uncertain frame:
    Canvas shows: auto boxes in orange dashed border, "73%" badge
    If box is correct:   press C → "✓ Confirm" → source becomes 'manual'
    If box is wrong:     select → Delete → draw correct box
    Click "Save All"    → PUT /api/annotations/{auto_id} (updates source/label)
                        → POST new manual annotations
```

---

## 9. The Database — Tables and Relationships

```
videos (1)
  ├── frames (N)  — ON DELETE CASCADE
  │     ├── embeddings (0..1)  — ON DELETE CASCADE
  │     └── annotations (N)   — ON DELETE CASCADE
```

**Cascade deletes** mean: delete a video → all its frames, embeddings, and annotations are automatically deleted. No orphan data.

**Indexes**:
```sql
idx_frames_video        -- Fast: "give me all frames for video X"
idx_frames_video_idx    -- Unique: "no duplicate frame_index per video"
idx_frames_sampled      -- Fast: "give me sampled frames for video X"  ← added in v2
idx_embeddings_frame    -- Fast: "give me embedding for frame X"
idx_annotations_frame   -- Fast: "give me all annotations for frame X"
```

**New columns added by `migrate_v2.sql`**:

| Table | Column | Type | Default | Purpose |
|-------|--------|------|---------|---------|
| `frames` | `is_sampled` | BOOLEAN | FALSE | Set to TRUE for FPS-selected frames (Phase 2) |
| `videos` | `yolo_model_path` | TEXT | NULL | Stores path to best.pt after training (Phase 4) |

`is_sampled` is a boolean flag rather than a separate table because:
- No extra join needed when loading all frames
- The UI filter (`sampled_only=true`) becomes a simple `WHERE is_sampled=TRUE`
- Resetting sampling (if you want to re-run FPS) is one `UPDATE` statement

---

## 10. Why GPU / What Happens Without It?

### EfficientNet-B4 (Phase 1 Embedding)

```python
self._device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
```

| | GPU (CUDA) | CPU |
|--|--|--|
| Batch of 16 frames @ 380×380 | ~20ms | ~800ms |
| 60-frame video | ~5 seconds | ~3 minutes |
| 200-frame video | ~20 seconds | ~10 minutes |

On CPU, progress is visible now — the per-batch logs and tqdm show exactly which batch it is on.

### YOLOv8-nano Training (Phase 4)

YOLOv8-nano is specifically designed to be trainable on CPU for small datasets. With 12–20 annotated frames:

| | GPU (CUDA) | CPU |
|--|--|--|
| 50 epochs, 12 images | ~45 seconds | ~8–12 minutes |
| 50 epochs, 50 images | ~2 minutes | ~25–40 minutes |

Ultralytics auto-detects CUDA and uses it if present. No code changes needed.

### YOLOv8 Inference (Phase 5 Auto-Annotation)

| | GPU | CPU |
|--|--|--|
| Per frame @ 640×640 | ~5ms | ~200ms |
| 140 frames | ~1 second | ~28 seconds |
| 500 frames | ~3 seconds | ~100 seconds |

CPU inference is fast enough that Phase 5 is practical even without a GPU.

### Summary: What you lose without GPU

- Phase 1 is slower (minutes instead of seconds for long videos) — but progress bars make it visible
- Phase 4 is slower (10–40 min instead of <2 min) — but Ultralytics prints progress
- Phase 5 is slower but still finishes in reasonable time

---

## 11. How to Extend / Upgrade the Project

### Swap the embedder to your HyperSL model

1. Create `providers/embedder/hypersl.py`:
```python
class HyperSLEmbedder(BaseEmbedder):
    def embed(self, images: list[np.ndarray]) -> np.ndarray: ...
    @property
    def model_version(self) -> str: return "hypersl_v1"
    @property
    def embedding_dim(self) -> int: return 256
```

2. In `dependencies.py`, change ONE line:
```python
return HyperSLEmbedder(checkpoint_path=str(settings.ssl_checkpoint))
```

Zero other changes anywhere. The FPS sampling, FAISS indexing, and all DB calls are embedding-dimension agnostic.

### Upgrade FAISS from Flat to IVF (when you have 100k+ frames)

In `providers/vector_store/faiss_flat.py`, change:
```python
# Before (exact search):
self._index = faiss.IndexFlatL2(dim)

# After (approximate, 100x faster at scale):
quantizer = faiss.IndexFlatL2(dim)
self._index = faiss.IndexIVFFlat(quantizer, dim, n_cells=100)
self._index.train(initial_embeddings)   # IVF needs a training step
```

Same provider interface. Zero other code changes.

### Upgrade from YOLOv8-nano to a larger YOLO model

In `services/training_service.py`, change the model name:
```python
# Before (fastest, smallest):
model = YOLO("yolov8n.pt")

# After (more accurate, slower to train):
model = YOLO("yolov8s.pt")   # small
model = YOLO("yolov8m.pt")   # medium
```

One line. Requires more GPU memory and training time.

### Add a second review round (iterative active learning)

After reviewing Phase 5 auto-annotations, you can iteratively improve the model:
1. Click "Train" again → `train_yolo_task` now has more labelled data (manual + confirmed auto)
2. Re-run "Auto-Annotate" → new predictions are better
3. Review again with a tighter confidence slider (0.7 instead of 0.5)

This is the active learning loop: each round improves the model.

### Add similarity-based suggestions (FAISS-powered)

After Phase 1, a "Find similar frames" feature can be added using the existing FAISS index:
```python
# In annotation_service.py:
similar = self._vs.search(current_frame_embedding, top_k=3)
for similar_frame_id, distance in similar:
    existing_annotations = await self._db.get_annotations(similar_frame_id)
    if existing_annotations and distance < 0.3:   # similar enough
        for ann in existing_annotations:
            ann.confidence = 1.0 - distance        # lower confidence for auto
            ann.source = "auto"
            await self._db.save_annotation(new_frame_id, ann)
```

This would add a third auto-annotation strategy (alongside YOLOv8): "show me what a similar already-annotated frame has."

---

## 12. Quick Reference Table

| Question | Answer |
|----------|--------|
| Where do frame images live on disk? | `data/frames/<video_id>/<index>.jpg` |
| Where is the EfficientNet checkpoint? | `checkpoints/efficientnet_b4.pth` |
| Where is the YOLO checkpoint? | `checkpoints/yolo_<video_id>/best.pt` |
| Where is the FAISS index? | `checkpoints/faiss.index` + `.ids` |
| What does Phase 1 do? | Extract frames, embed with EfficientNet-B4, index in FAISS |
| What does Phase 2 do? | Farthest Point Sampling: pick 10% most diverse frames |
| What does Phase 3 do? | You manually annotate the sampled frames |
| What does Phase 4 do? | Fine-tune YOLOv8-nano on your manual annotations |
| What does Phase 5 do? | Auto-annotate all frames with the trained YOLO model |
| What does the worker terminal show? | All tqdm progress bars (FFmpeg, disk-save, FPS, YOLO epochs, auto-annotation) |
| What does FastAPI do? | Serve UI, handle HTTP requests, enqueue jobs |
| What does Redis do? | Pass job messages from FastAPI → Worker |
| What does PostgreSQL do? | Store everything permanently |
| To swap the embedder? | Edit `dependencies.py` only |
| Embedding dimension? | 1792 (EfficientNet-B4 penultimate layer) |
| Coordinate system for boxes? | Normalized [0,1] corner-based (x,y = top-left, w,h = size) |
| YOLO label format? | Class index, then center-x, center-y, w, h (normalized) |
| Video status lifecycle? | pending → processing → done or failed |
| How is `is_sampled` set? | `UPDATE frames SET is_sampled=TRUE` by `SamplingService` |
| How does the UI know training is done? | `video.yolo_model_path` is non-null in API response |
| How does Review mode work? | `GET /frames?max_confidence=X` returns only uncertain frames |
| What does "Confirm auto" (C key) do? | Changes `source='auto'` to `source='manual'`, removes dashed border |
| How to train the SSL model? | `python providers/embedder/train_ssl.py --data_dir data/frames --epochs 20` |
| Manual vs. auto boxes in canvas? | Manual: solid colored border. Auto: orange dashed border + confidence % |
