CREATE TABLE jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  category_id TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'draft',
  publish_status TEXT NOT NULL DEFAULT '미게시',
  answers TEXT NOT NULL DEFAULT '{}',
  extra TEXT NOT NULL DEFAULT '{}',
  is_test INTEGER NOT NULL DEFAULT 0,
  gen_state TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
, uid TEXT NOT NULL DEFAULT '', mode TEXT NOT NULL DEFAULT '', published_at TEXT);

CREATE TABLE media (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  original_name TEXT NOT NULL,
  rel_path TEXT NOT NULL DEFAULT '',
  stored_name TEXT NOT NULL,
  kind TEXT NOT NULL,
  size INTEGER NOT NULL DEFAULT 0,
  width INTEGER, height INTEGER,
  sort INTEGER NOT NULL DEFAULT 0,
  thumb_candidate INTEGER NOT NULL DEFAULT 0,
  excluded INTEGER NOT NULL DEFAULT 0,
  part INTEGER,
  group_name TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'upload',
  created_at TEXT NOT NULL
, src_path TEXT NOT NULL DEFAULT '', fingerprint TEXT NOT NULL DEFAULT '', full_quality INTEGER NOT NULL DEFAULT 0, thumb_slot TEXT NOT NULL DEFAULT '', thumb_part INTEGER);

CREATE TABLE drafts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  part INTEGER NOT NULL DEFAULT 1,
  version INTEGER NOT NULL DEFAULT 1,
  source TEXT NOT NULL,
  manuscript TEXT NOT NULL DEFAULT '',
  memo TEXT NOT NULL DEFAULT '',
  thumb_text TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

CREATE TABLE thumbnails (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  part INTEGER NOT NULL DEFAULT 1,
  params TEXT NOT NULL DEFAULT '{}',
  file TEXT NOT NULL,
  created_at TEXT NOT NULL
, source TEXT NOT NULL DEFAULT 'template', name TEXT NOT NULL DEFAULT '');

CREATE TABLE result_files (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  part INTEGER NOT NULL DEFAULT 1,
  kind TEXT NOT NULL DEFAULT 'image',
  name TEXT NOT NULL,
  path TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'work',
  created_at TEXT NOT NULL
);

CREATE TABLE music (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  artist TEXT NOT NULL DEFAULT '',
  url TEXT NOT NULL DEFAULT '',
  variant TEXT NOT NULL DEFAULT '',
  norm_key TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
, scope TEXT NOT NULL DEFAULT 'blog', manual_state TEXT NOT NULL DEFAULT '', manual_at TEXT, extra TEXT NOT NULL DEFAULT '{}', manual_seq INTEGER);

CREATE TABLE music_uses (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  music_id INTEGER NOT NULL REFERENCES music(id) ON DELETE CASCADE,
  job_id INTEGER,
  part INTEGER NOT NULL DEFAULT 1,
  pick TEXT NOT NULL DEFAULT 'auto',
  state TEXT NOT NULL DEFAULT 'reserved',
  post_title TEXT NOT NULL DEFAULT '',
  post_url TEXT NOT NULL DEFAULT '',
  published_at TEXT,
  verify TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
, post_id INTEGER);

CREATE TABLE blog_posts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  blog_id TEXT NOT NULL DEFAULT '',
  log_no TEXT NOT NULL DEFAULT '',
  url TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL DEFAULT '',
  category_no TEXT NOT NULL DEFAULT '',
  category_name TEXT NOT NULL DEFAULT '',
  published_at TEXT,
  date_source TEXT NOT NULL DEFAULT '',
  job_id INTEGER,
  part INTEGER,
  link_state TEXT NOT NULL DEFAULT '',
  folder_path TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'sync',
  music_state TEXT NOT NULL DEFAULT '',
  music_line TEXT NOT NULL DEFAULT '',
  music_url TEXT NOT NULL DEFAULT '',
  music_checked_at TEXT,
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE folder_links (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER,
  post_id INTEGER,
  path TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'pending',
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE folder_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  link_id INTEGER,
  job_id INTEGER,
  action TEXT NOT NULL,
  src TEXT NOT NULL DEFAULT '',
  dst TEXT NOT NULL DEFAULT '',
  files INTEGER NOT NULL DEFAULT 0,
  bytes INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'done',
  message TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);

CREATE TABLE revisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  run TEXT NOT NULL,
  mode TEXT NOT NULL DEFAULT 'codex',
  state TEXT NOT NULL DEFAULT 'waiting',
  request TEXT NOT NULL DEFAULT '',
  targets TEXT NOT NULL DEFAULT '[]',
  refs TEXT NOT NULL DEFAULT '[]',
  base TEXT NOT NULL DEFAULT '{}',
  items TEXT NOT NULL DEFAULT '[]',
  message TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE materials (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  ctype TEXT NOT NULL DEFAULT 'instatoon',
  direction TEXT NOT NULL DEFAULT '',
  job_id INTEGER,
  post_url TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'manual',
  favorite INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'todo',
  memo TEXT NOT NULL DEFAULT '',
  results TEXT NOT NULL DEFAULT '[]',
  norm_key TEXT NOT NULL DEFAULT '',
  ext_key TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
, body TEXT NOT NULL DEFAULT '', targets TEXT NOT NULL DEFAULT '[]', attachments TEXT NOT NULL DEFAULT '[]', source_ref TEXT NOT NULL DEFAULT '{}', fact_mode TEXT NOT NULL DEFAULT '', plat_state TEXT NOT NULL DEFAULT '{}', archived INTEGER NOT NULL DEFAULT 0);

CREATE TABLE contents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ctype TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  material_id INTEGER,
  job_id INTEGER,
  state TEXT NOT NULL DEFAULT 'draft',
  options TEXT NOT NULL DEFAULT '{}',
  platforms TEXT NOT NULL DEFAULT '{}',
  results TEXT NOT NULL DEFAULT '[]',
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
, current_version INTEGER, published_version INTEGER, post_url TEXT NOT NULL DEFAULT '', published_at TEXT);

CREATE TABLE shortforms (
  job_id INTEGER PRIMARY KEY,
  state TEXT NOT NULL DEFAULT 'none',
  current_version INTEGER,
  last_task TEXT NOT NULL DEFAULT '{}',
  platforms TEXT NOT NULL DEFAULT '{}',
  media_dir TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE shortform_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL,
  version INTEGER NOT NULL,
  parent INTEGER,
  kind TEXT NOT NULL DEFAULT 'create',
  dir TEXT NOT NULL,
  recommended TEXT NOT NULL DEFAULT '',
  selected TEXT NOT NULL DEFAULT '',
  standard_id TEXT NOT NULL DEFAULT '',
  prompt_version TEXT NOT NULL DEFAULT '',
  request TEXT NOT NULL DEFAULT '{}',
  changes TEXT NOT NULL DEFAULT '[]',
  verification TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  UNIQUE(job_id, version)
);

CREATE TABLE shortform_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL,
  task TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL DEFAULT '',
  message TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

CREATE TABLE weekly_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  category TEXT NOT NULL,
  week_id TEXT NOT NULL,
  state TEXT NOT NULL,
  job_id INTEGER,
  run_id TEXT NOT NULL DEFAULT '',
  lease_until TEXT,
  heartbeat_at TEXT,
  attempts INTEGER NOT NULL DEFAULT 1,
  message TEXT NOT NULL DEFAULT '',
  history TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(category, week_id)
);

CREATE TABLE travel_units (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL,
  unit_key TEXT NOT NULL,
  days TEXT NOT NULL DEFAULT '[]',
  state TEXT NOT NULL DEFAULT 'none',
  current_version INTEGER,
  plan TEXT NOT NULL DEFAULT '{}',
  last_task TEXT NOT NULL DEFAULT '{}',
  platforms TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(job_id, unit_key)
);

CREATE TABLE travel_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  unit_id INTEGER NOT NULL,
  version INTEGER NOT NULL,
  parent INTEGER,
  kind TEXT NOT NULL DEFAULT 'create',
  dir TEXT NOT NULL,
  recommended TEXT NOT NULL DEFAULT '',
  selected TEXT NOT NULL DEFAULT '',
  standard_id TEXT NOT NULL DEFAULT '',
  changes TEXT NOT NULL DEFAULT '[]',
  verification TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  UNIQUE(unit_id, version)
);

CREATE TABLE derive_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL,
  fingerprint TEXT NOT NULL,
  source_revision TEXT NOT NULL DEFAULT '',
  prompt_version TEXT NOT NULL DEFAULT '',
  trigger TEXT NOT NULL DEFAULT 'manual',
  state TEXT NOT NULL DEFAULT 'queued',
  items TEXT NOT NULL DEFAULT '[]',
  message TEXT NOT NULL DEFAULT '',
  usage TEXT NOT NULL DEFAULT '{}',
  source TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE content_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  content_id INTEGER NOT NULL,
  version INTEGER NOT NULL,
  parent INTEGER,
  kind TEXT NOT NULL DEFAULT 'create',
  dir TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'made',
  changed TEXT NOT NULL DEFAULT '[]',
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  UNIQUE(content_id, version)
);

CREATE INDEX idx_media_job ON media(job_id);

CREATE INDEX idx_drafts_job ON drafts(job_id, part);

CREATE INDEX idx_music_key ON music(norm_key);

CREATE INDEX idx_music_uses_job ON music_uses(job_id, part);

CREATE INDEX idx_music_uses_music ON music_uses(music_id);

CREATE UNIQUE INDEX idx_blog_posts_key ON blog_posts(blog_id, log_no) WHERE log_no != '';

CREATE INDEX idx_blog_posts_job ON blog_posts(job_id, part);

CREATE INDEX idx_folder_links_job ON folder_links(job_id);

CREATE INDEX idx_revisions_job ON revisions(job_id);

CREATE INDEX idx_materials_key ON materials(norm_key);

CREATE INDEX idx_materials_job ON materials(job_id);

CREATE INDEX idx_contents_type ON contents(ctype);

CREATE INDEX idx_sfv_job ON shortform_versions(job_id);

CREATE INDEX idx_sfl_job ON shortform_log(job_id);

CREATE INDEX idx_tu_job ON travel_units(job_id);

CREATE INDEX idx_tv_unit ON travel_versions(unit_id);

CREATE INDEX idx_dr_job ON derive_runs(job_id);

CREATE INDEX idx_dr_fp ON derive_runs(fingerprint);

CREATE INDEX idx_cv_content ON content_versions(content_id);
PRAGMA user_version=9;
