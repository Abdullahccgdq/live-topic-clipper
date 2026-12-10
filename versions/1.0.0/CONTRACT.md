# Implementation contract v1

Package root: reusable-skills/live-topic-clipper. New package only; never alter original footage, original scripts, Profile or installed dependencies. Standard-library orchestration; optional faster-whisper/numpy (ASR interpreter) and openpyxl (XLSX reader). No downloads or installers.

## Shared module scripts/common.py (lead owns)

- `class ClipError(RuntimeError)`.
- `read_json(path)` UTF-8-sig.
- `json_hash(value)` SHA256 canonical JSON.
- `fingerprint(path)` => dict `path,size,mtime_ns,sample_sha256` using first and last 1 MiB, explicitly a sampled identity, not full-content verification. Files must exist.
- `write_json(path,data)` creates parent; atomic write with unique sibling pending file; if final exists, same JSON reused, different JSON fails. Never delete existing artifacts; verify absolute pending/final parent confinement before rename.
- `run_command(argv,log_dir,label)` => `(stdout_path, stderr_path, elapsed_seconds)`, stdout/stderr redirected to unique regular files, never PIPE; failure raises ClipError with log paths; commands never shell=True.
- `probe_media(path,ffprobe,log_dir)` uses run_command + `-show_streams -show_format -of json`.
- `clock(seconds, srt=False)` HH:MM:SS.mmm or HH:MM:SS,mmm.
- `safe_name(text)` portable filename.

## job JSON

`schema_version:1, project_id, video, topics, output_dir, tools:{ffmpeg,ffprobe}, transcript?:path, asr:{python?:path,model?:path,device:'cuda'|'cpu',compute_type?:str,chunk_seconds:600,context_seconds:5,language:'zh'}, review:{window_seconds:2100,context_seconds:30}, export:{head_margin_seconds:.7,tail_margin_seconds:.7,keyframe_lookback_seconds:10,max_start_pre_roll_seconds:12,decode_seconds:.6}`.

All input/config paths relative to job file, resolve before subprocess. CLI lead creates immutable run id from sampled footage fingerprint, topics content hash, transcript fingerprint if supplied, model signature and effective settings. Output run_dir = output_dir/run_id[:16]. No hardcoded original paths or clip/topic counts.

Normalized topics is list of `{id,title,content,category,notes,score,blocked}`. CSV/JSON/XLSX supported by lead. transcript canonical `{segments:[{id:'S000001',start,end,text,words?:[],avg_logprob?:float,no_speech_prob?:float}]}`, video-relative seconds. Source duration from ffprobe. Imported SRT/JSON supported by lead; no fake word timings. Gaps and overlapping ASR segments allowed; trim exact duplicates only.

Review canonical `{schema_version:1,run_id,coverage:[{start,end}],items:[{topic_id,start,end,title,status:'ready'|'held'|'partial',reason,evidence_ids:[],exclusions:[{start,end,reason}]}],not_observed_topic_ids:[]}`. Items require finite numeric start<end and real evidence ids, including held. Entire timeline coverage required before global not-found/delivery (review packets scope only). Cross-boundary unresolved ranges held, parent writes combined review once; leaf results may be combined by controller. Partial is explicitly incomplete output, held never exported. blocked topics cannot be ready/partial. Global exclusions union all item exclusions; core/export intervals must avoid all exclusions. Evidence validated by lead before calling media.

## scripts/asr.py (child owns)

CLI `--audio PATH --model PATH --output DIR --device cuda|cpu --compute-type TYPE --chunk-seconds 600 --context-seconds 5 --language zh`.
Use `common` from same scripts directory. Existing local model only, `HF_HUB_OFFLINE=1`, `local_files_only=True`, no packages downloaded. Register Windows DLL paths process-local only. 16kHz mono PCM16 WAV, source timeline preserved (no concatenated-silence shifts), optional VAD. Fingerprint source+model files+all decoding knobs in each chunk and aggregate; never reuse by path alone. Cache under output/cache_key/ so changed params/input produces a new directory. Persist every chunk, produce `progress.jsonl` append log and stdout short events. Context overlap retains whole segments by midpoint; normalize ids; exact contained duplicate text may dedup, retain probabilities and real word timestamps. Invalid chunk/aggregate must fail clearly instead of overwriting or silently trusting. Aggregate path output/cache_key/transcript.json; emit finished event containing actual transcript path. Allow `--merge-only` to aggregate already complete cache without loading model; no busy polling.

## scripts/media.py (child owns)

Function `export_clip(*, source:Path, source_info:dict, clip:dict, exclusions:list, settings:dict, ffmpeg:str, ffprobe:str, target_dir:Path, log_dir:Path) -> dict`.
clip from lead plan has `clip_id,topic_id,start,end,title,status,reason,category`.
- Output `.mov` via -map first video & first audio when available, -c copy -map_metadata 0 -avoid_negative_ts make_zero -movflags +faststart -n. Preserve source video codec/pixel format/color/dimensions/rotation/audio codec/rate/channels generically (not only H264 10bit). No audio source is permitted.
- Choose preceding keyframe from bounded ffprobe packet interval. Missing safe keyframe expands lookback only up to configured bound or fail; no full 42GB hashing/scanning default.
- Padding may shrink to exclusion/adjacent forbidden bounds, but final actual interval must not intersect exclusion. Never silently export forbidden content.
- Find first output video packet SHA256 in source packet sample to compute exact source/output offset; use that for subtitle timing. Validate first packet keyframe, duration and core coverage with frame-sized tolerance, metadata preservation including video color and rotation when present. Any unsafe keyframe expansion fails clearly.
- Resume only with matching input signature and output fingerprints from receipt; a lone existing MOV without a trusted completed receipt must fail, never overwrite. Reuse validates existence+fingerprint. Prefer sidecar receipt only after checks completed.
- Decode head and tail duration setting using regular-file logs (common.run_command) and ffmpeg null sink (`os.devnull`). Treat nonempty error logs as failure. Decode checks are bounded integrity checks, not full listening.
- Return relative/absolute output path string fields `file,copy_source_start,copy_source_end,subtitle_offset,output_duration,size_bytes,verification,output_fingerprint` plus clip metadata. lead generates SRT/TXT from transcript afterward.
- Do not emit completed receipt before checks passed; never claim all video packets fully hashed.

## Division

lead: common, controller `clipper.py`, topic parsing, imported transcript parsing, review contract/plan merge, SRT/TXT/CSV/HTML generation, docs/examples/schemas, integration tests/package zip.
child: only scripts/asr.py and scripts/media.py. Tests child later separate test file. No writes outside package, do not install, do not run on full real footage. Communicate integration assumptions promptly.
