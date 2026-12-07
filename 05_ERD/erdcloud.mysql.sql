CREATE TABLE `jobs` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `category_id` TEXT NOT NULL,
  `title` TEXT NOT NULL,
  `status` TEXT NOT NULL,
  `publish_status` TEXT NOT NULL,
  `answers` TEXT NOT NULL,
  `extra` TEXT NOT NULL,
  `is_test` BIGINT NOT NULL,
  `gen_state` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  `updated_at` TEXT NOT NULL,
  `uid` TEXT NOT NULL,
  `mode` TEXT NOT NULL,
  `published_at` TEXT
);

CREATE TABLE `media` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `job_id` BIGINT NOT NULL,
  `original_name` TEXT NOT NULL,
  `rel_path` TEXT NOT NULL,
  `stored_name` TEXT NOT NULL,
  `kind` TEXT NOT NULL,
  `size` BIGINT NOT NULL,
  `width` BIGINT,
  `height` BIGINT,
  `sort` BIGINT NOT NULL,
  `thumb_candidate` BIGINT NOT NULL,
  `excluded` BIGINT NOT NULL,
  `part` BIGINT,
  `group_name` TEXT NOT NULL,
  `note` TEXT NOT NULL,
  `source` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  `src_path` TEXT NOT NULL,
  `fingerprint` TEXT NOT NULL,
  `full_quality` BIGINT NOT NULL,
  `thumb_slot` TEXT NOT NULL,
  `thumb_part` BIGINT,
  FOREIGN KEY (`job_id`) REFERENCES `jobs` (`id`) ON DELETE CASCADE
);

CREATE TABLE `drafts` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `job_id` BIGINT NOT NULL,
  `part` BIGINT NOT NULL,
  `version` BIGINT NOT NULL,
  `source` TEXT NOT NULL,
  `manuscript` TEXT NOT NULL,
  `memo` TEXT NOT NULL,
  `thumb_text` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  FOREIGN KEY (`job_id`) REFERENCES `jobs` (`id`) ON DELETE CASCADE
);

CREATE TABLE `thumbnails` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `job_id` BIGINT NOT NULL,
  `part` BIGINT NOT NULL,
  `params` TEXT NOT NULL,
  `file` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  `source` TEXT NOT NULL,
  `name` TEXT NOT NULL,
  FOREIGN KEY (`job_id`) REFERENCES `jobs` (`id`) ON DELETE CASCADE
);

CREATE TABLE `result_files` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `job_id` BIGINT NOT NULL,
  `part` BIGINT NOT NULL,
  `kind` TEXT NOT NULL,
  `name` TEXT NOT NULL,
  `path` TEXT NOT NULL,
  `source` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  FOREIGN KEY (`job_id`) REFERENCES `jobs` (`id`) ON DELETE CASCADE
);

CREATE TABLE `music` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `title` TEXT NOT NULL,
  `artist` TEXT NOT NULL,
  `url` TEXT NOT NULL,
  `variant` TEXT NOT NULL,
  `norm_key` TEXT NOT NULL,
  `note` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  `updated_at` TEXT NOT NULL,
  `scope` TEXT NOT NULL,
  `manual_state` TEXT NOT NULL,
  `manual_at` TEXT,
  `extra` TEXT NOT NULL,
  `manual_seq` BIGINT
);

CREATE TABLE `music_uses` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `music_id` BIGINT NOT NULL,
  `job_id` BIGINT,
  `part` BIGINT NOT NULL,
  `pick` TEXT NOT NULL,
  `state` TEXT NOT NULL,
  `post_title` TEXT NOT NULL,
  `post_url` TEXT NOT NULL,
  `published_at` TEXT,
  `verify` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  `updated_at` TEXT NOT NULL,
  `post_id` BIGINT,
  FOREIGN KEY (`music_id`) REFERENCES `music` (`id`) ON DELETE CASCADE
);

CREATE TABLE `blog_posts` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `blog_id` TEXT NOT NULL,
  `log_no` TEXT NOT NULL,
  `url` TEXT NOT NULL,
  `title` TEXT NOT NULL,
  `category_no` TEXT NOT NULL,
  `category_name` TEXT NOT NULL,
  `published_at` TEXT,
  `date_source` TEXT NOT NULL,
  `job_id` BIGINT,
  `part` BIGINT,
  `link_state` TEXT NOT NULL,
  `folder_path` TEXT NOT NULL,
  `source` TEXT NOT NULL,
  `music_state` TEXT NOT NULL,
  `music_line` TEXT NOT NULL,
  `music_url` TEXT NOT NULL,
  `music_checked_at` TEXT,
  `note` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  `updated_at` TEXT NOT NULL
);

CREATE TABLE `folder_links` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `job_id` BIGINT,
  `post_id` BIGINT,
  `path` TEXT NOT NULL,
  `state` TEXT NOT NULL,
  `note` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  `updated_at` TEXT NOT NULL
);

CREATE TABLE `folder_log` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `link_id` BIGINT,
  `job_id` BIGINT,
  `action` TEXT NOT NULL,
  `src` TEXT NOT NULL,
  `dst` TEXT NOT NULL,
  `files` BIGINT NOT NULL,
  `bytes` BIGINT NOT NULL,
  `state` TEXT NOT NULL,
  `message` TEXT NOT NULL,
  `detail` TEXT NOT NULL,
  `created_at` TEXT NOT NULL
);

CREATE TABLE `revisions` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `job_id` BIGINT NOT NULL,
  `run` TEXT NOT NULL,
  `mode` TEXT NOT NULL,
  `state` TEXT NOT NULL,
  `request` TEXT NOT NULL,
  `targets` TEXT NOT NULL,
  `refs` TEXT NOT NULL,
  `base` TEXT NOT NULL,
  `items` TEXT NOT NULL,
  `message` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  `updated_at` TEXT NOT NULL,
  FOREIGN KEY (`job_id`) REFERENCES `jobs` (`id`) ON DELETE CASCADE
);

CREATE TABLE `materials` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `title` TEXT NOT NULL,
  `ctype` TEXT NOT NULL,
  `direction` TEXT NOT NULL,
  `job_id` BIGINT,
  `post_url` TEXT NOT NULL,
  `source` TEXT NOT NULL,
  `favorite` BIGINT NOT NULL,
  `state` TEXT NOT NULL,
  `memo` TEXT NOT NULL,
  `results` TEXT NOT NULL,
  `norm_key` TEXT NOT NULL,
  `ext_key` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  `updated_at` TEXT NOT NULL,
  `body` TEXT NOT NULL,
  `targets` TEXT NOT NULL,
  `attachments` TEXT NOT NULL,
  `source_ref` TEXT NOT NULL,
  `fact_mode` TEXT NOT NULL,
  `plat_state` TEXT NOT NULL,
  `archived` BIGINT NOT NULL
);

CREATE TABLE `contents` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `ctype` TEXT NOT NULL,
  `title` TEXT NOT NULL,
  `material_id` BIGINT,
  `job_id` BIGINT,
  `state` TEXT NOT NULL,
  `options` TEXT NOT NULL,
  `platforms` TEXT NOT NULL,
  `results` TEXT NOT NULL,
  `note` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  `updated_at` TEXT NOT NULL,
  `current_version` BIGINT,
  `published_version` BIGINT,
  `post_url` TEXT NOT NULL,
  `published_at` TEXT
);

CREATE TABLE `shortforms` (
  `job_id` BIGINT NOT NULL PRIMARY KEY,
  `state` TEXT NOT NULL,
  `current_version` BIGINT,
  `last_task` TEXT NOT NULL,
  `platforms` TEXT NOT NULL,
  `media_dir` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  `updated_at` TEXT NOT NULL
);

CREATE TABLE `shortform_versions` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `job_id` BIGINT NOT NULL,
  `version` BIGINT NOT NULL,
  `parent` BIGINT,
  `kind` TEXT NOT NULL,
  `dir` TEXT NOT NULL,
  `recommended` TEXT NOT NULL,
  `selected` TEXT NOT NULL,
  `standard_id` TEXT NOT NULL,
  `prompt_version` TEXT NOT NULL,
  `request` TEXT NOT NULL,
  `changes` TEXT NOT NULL,
  `verification` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  UNIQUE (job_id, version)
);

CREATE TABLE `shortform_log` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `job_id` BIGINT NOT NULL,
  `task` TEXT NOT NULL,
  `kind` TEXT NOT NULL,
  `state` TEXT NOT NULL,
  `message` TEXT NOT NULL,
  `detail` TEXT NOT NULL,
  `created_at` TEXT NOT NULL
);

CREATE TABLE `weekly_runs` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `category` VARCHAR(191) NOT NULL,
  `week_id` VARCHAR(191) NOT NULL,
  `state` TEXT NOT NULL,
  `job_id` BIGINT,
  `run_id` TEXT NOT NULL,
  `lease_until` TEXT,
  `heartbeat_at` TEXT,
  `attempts` BIGINT NOT NULL,
  `message` TEXT NOT NULL,
  `history` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  `updated_at` TEXT NOT NULL,
  UNIQUE (category, week_id)
);

CREATE TABLE `travel_units` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `job_id` BIGINT NOT NULL,
  `unit_key` VARCHAR(191) NOT NULL,
  `days` TEXT NOT NULL,
  `state` TEXT NOT NULL,
  `current_version` BIGINT,
  `plan` TEXT NOT NULL,
  `last_task` TEXT NOT NULL,
  `platforms` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  `updated_at` TEXT NOT NULL,
  UNIQUE (job_id, unit_key)
);

CREATE TABLE `travel_versions` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `unit_id` BIGINT NOT NULL,
  `version` BIGINT NOT NULL,
  `parent` BIGINT,
  `kind` TEXT NOT NULL,
  `dir` TEXT NOT NULL,
  `recommended` TEXT NOT NULL,
  `selected` TEXT NOT NULL,
  `standard_id` TEXT NOT NULL,
  `changes` TEXT NOT NULL,
  `verification` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  UNIQUE (unit_id, version)
);

CREATE TABLE `derive_runs` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `job_id` BIGINT NOT NULL,
  `fingerprint` TEXT NOT NULL,
  `source_revision` TEXT NOT NULL,
  `prompt_version` TEXT NOT NULL,
  `trigger` TEXT NOT NULL,
  `state` TEXT NOT NULL,
  `items` TEXT NOT NULL,
  `message` TEXT NOT NULL,
  `usage` TEXT NOT NULL,
  `source` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  `updated_at` TEXT NOT NULL
);

CREATE TABLE `content_versions` (
  `id` BIGINT NOT NULL PRIMARY KEY,
  `content_id` BIGINT NOT NULL,
  `version` BIGINT NOT NULL,
  `parent` BIGINT,
  `kind` TEXT NOT NULL,
  `dir` TEXT NOT NULL,
  `state` TEXT NOT NULL,
  `changed` TEXT NOT NULL,
  `note` TEXT NOT NULL,
  `created_at` TEXT NOT NULL,
  UNIQUE (content_id, version)
);