// Mirrors backend/app/schemas. Keep in sync when the API changes.

export interface Library {
  id: number
  name: string
  slug: string
  default_kindle_target_id: number | null
  created_at: string
  book_count: number
  trash_count: number
}

export interface Folder {
  id: number
  library_id: number
  parent_id: number | null
  name: string
  created_at: string
  book_count: number
}

export type SortField = 'created_at' | 'title' | 'author' | 'published_year' | 'last_sent'
export type SortOrder = 'asc' | 'desc'

/** Mirrors the asset's conversion for every library holding it (backend services/conversion). */
export type ConversionStatus = 'pending' | 'queued' | 'converting' | 'ready' | 'failed'

export interface Book {
  id: number
  library_id: number
  folder_id: number | null
  title: string
  author: string | null
  series: string | null
  series_index: number | null
  language: string | null
  isbn: string | null
  published_year: number | null
  is_favorite: boolean
  /** Fraction read in [0, 1], or null when unread. */
  reading_progress: number | null
  /** Last EPUB CFI position for resuming in the reader. */
  reading_cfi: string | null
  conversion_status: ConversionStatus
  format: string
  has_cover: boolean
  /** Dominant colour of the cover, shown while it loads. */
  cover_color: string | null
  /** Cache key for the cover URL (`?v=`); changes whenever the cover does. */
  cover_version: string | null
  created_at: string
  updated_at: string
  deleted_at: string | null
  last_sent_at: string | null
  /** Size of book.epub, or null while there is none. */
  epub_size_bytes: number | null
  /** Latest delivery attempt per Kindle, newest first. */
  sends: SendBadge[]
}

export interface Asset {
  id: number
  original_sha256: string
  original_filename: string
  original_format: string
  original_size_bytes: number
  epub_ready: boolean
  epub_size_bytes: number | null
  has_cover: boolean
  cover_source: string | null
}

export interface LibraryRef {
  library_id: number
  library_name: string
  library_slug: string
  book_id: number
}

export interface BookDetail extends Book {
  description: string | null
  publisher: string | null
  notes: string | null
  /** Where each field came from: filename, ai, embedded, provider:<name>, applied:<name>, user. */
  metadata_sources: Record<string, string>
  enriched_at: string | null
  asset: Asset
  folder_path: Folder[]
  also_in: LibraryRef[]
  /** Where Discover fetched the file from; null for uploads. */
  source: BookSource | null
}

export interface BookSource {
  ref: string
  label: string
  url: string | null
}

export interface BookPage {
  items: Book[]
  total: number
  page: number
  limit: number
}

export interface TrashPage extends BookPage {
  retention_days: number
}

export interface EmptyTrashResponse {
  purged: number
}

export type BookUpdate = Partial<
  Pick<
    BookDetail,
    | 'title'
    | 'author'
    | 'series'
    | 'series_index'
    | 'language'
    | 'isbn'
    | 'published_year'
    | 'publisher'
    | 'description'
    | 'notes'
    | 'is_favorite'
    | 'reading_progress'
    | 'reading_cfi'
    | 'folder_id'
  >
>

export interface BookQuery {
  folder_id?: number | null
  include_subfolders?: boolean
  q?: string
  favorite?: boolean
  format?: string[]
  language?: string[]
  conversion_status?: ConversionStatus
  sent?: boolean
  sort?: SortField
  order?: SortOrder
  page?: number
  limit?: number
}

export interface UploadResult {
  filename: string
  status: 'added' | 'skipped' | 'rejected'
  reason: string | null
  book: Book | null
  existing_book_id: number | null
}

export type BulkActionName =
  | 'move'
  | 'copy'
  | 'favorite'
  | 'unfavorite'
  | 'send'
  | 'convert'
  | 'enrich'
  | 'delete'
  | 'restore'
  | 'purge'

export interface BulkRequest {
  book_ids: number[]
  action: BulkActionName
  folder_id?: number | null
  target_library_id?: number
  target_folder_id?: number | null
  kindle_target_id?: number | null
  compress_if_needed?: boolean
}

export interface BulkResponse {
  action: BulkActionName
  affected: number[]
  created: number[]
  skipped: { book_id: number; reason: string }[]
}

export const SUPPORTED_FORMATS = ['epub', 'mobi', 'azw3', 'pdf', 'fb2', 'docx', 'rtf', 'txt'] as const

// --- Jobs -----------------------------------------------------------------------------------

export type JobStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
export type JobType =
  | 'convert'
  | 'enrich'
  | 'cover'
  | 'writeback'
  | 'send'
  | 'compress'
  | 'fetch'
  | 'catalog_sync'
  | 'clip'
export type ConvertMode = 'auto' | 'calibre' | 'ai_structured' | 'ai_agentic'

export interface Job {
  id: number
  type: JobType | string
  status: JobStatus
  progress: number
  progress_message: string | null
  error_message: string | null
  payload: { mode?: ConvertMode; model?: string; time_limit_minutes?: number } & Record<string, unknown>
  asset_id: number | null
  book_id: number | null
  book_ids: number[]
  title: string | null
  author: string | null
  format: string | null
  attempts: number
  cancel_requested: boolean
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface JobDetail extends Job {
  log_text: string
  result: EnrichResult | null
}

export interface JobPage {
  items: Job[]
  total: number
  active: number
}

export interface ConvertRequest {
  mode: ConvertMode
  model?: string | null
  time_limit_minutes?: number | null
}

// --- Metadata -------------------------------------------------------------------------------

export type MetadataField =
  | 'title'
  | 'author'
  | 'series'
  | 'series_index'
  | 'language'
  | 'isbn'
  | 'published_year'
  | 'publisher'
  | 'description'

export type MetadataValues = Partial<Record<MetadataField, string | number | null>>

export type ProviderName = 'bn' | 'google_books' | 'open_library'

export interface Candidate {
  provider: ProviderName | string
  provider_label: string
  provider_id: string
  meta: MetadataValues
  cover_url: string | null
  url: string | null
  score: number
  note: string | null
}

export interface EnrichResult {
  query?: { title: string | null; author: string | null; isbn: string | null }
  candidates: Candidate[]
  /** Per provider: "2 found", "unavailable: timed out", … */
  providers: Record<string, string>
  /** Provider whose record was applied automatically (same ISBN, or a sure match on upload). */
  applied: string | null
  applied_label?: string
  applied_fields?: string[]
}

export interface EnrichRequest {
  query?: string | null
  auto_apply?: boolean
  /** Apply a record carrying the book's own ISBN. */
  apply_isbn_match?: boolean
  lookup?: boolean
}

export interface EnrichApply {
  provider: string | null
  fields: MetadataValues
  cover_url?: string | null
}

export interface BookJobResponse {
  book: BookDetail
  job: JobDetail | null
}

export interface MetadataSettings {
  providers: Record<ProviderName, boolean>
  lookup_on_upload: boolean
  ai_cleanup: boolean
}

// --- Settings -------------------------------------------------------------------------------

export type AIKind = 'text' | 'vision'

export interface AIProfile {
  base_url: string | null
  model: string | null
  api_key_set: boolean
  api_key_hint: string | null
  configured: boolean
}

export type SMTPSecurity = 'starttls' | 'ssl' | 'none'

export interface SMTPSettings {
  host: string | null
  port: number | null
  security: SMTPSecurity
  username: string | null
  from_email: string | null
  password_set: boolean
  password_hint: string | null
  configured: boolean
}

export interface KindleSettings {
  /** Largest EPUB mailed as is, in MB (2^20 bytes). */
  size_limit_mb: number
}

/** Web clips (SPEC §3.11). */
export interface ClipsSettings {
  /** Where links shared to the app go (null: the first library). */
  library_id: number | null
  folder_id: number | null
  /** Let the text model choose the article's blocks. */
  ai_select: boolean
  /** The share page clips at once. */
  auto_submit: boolean
}

export interface AppSettings {
  ai: Record<AIKind, AIProfile>
  metadata: MetadataSettings
  smtp: SMTPSettings
  kindle: KindleSettings
  clips: ClipsSettings
}

/** Omit a field to keep it; `null` or `''` clears it. */
export interface SMTPSettingsPatch {
  host?: string | null
  port?: number | null
  security?: SMTPSecurity
  username?: string | null
  password?: string | null
  from_email?: string | null
}

/** Omit a field to keep it; `null` or `''` clears it. */
export interface AIProfilePatch {
  base_url?: string | null
  model?: string | null
  api_key?: string | null
}

export interface SettingsPatch {
  ai?: Partial<Record<AIKind, AIProfilePatch>>
  metadata?: Partial<Omit<MetadataSettings, 'providers'>> & { providers?: Partial<Record<ProviderName, boolean>> }
  smtp?: SMTPSettingsPatch
  kindle?: Partial<KindleSettings>
  clips?: Partial<ClipsSettings>
}

// --- Kindle & delivery ----------------------------------------------------------------------

export type SendStatus = 'sent' | 'failed'

export interface SendBadge {
  kindle_target_id: number | null
  /** The Kindle's name, or the address once the Kindle was removed. */
  target_name: string | null
  status: SendStatus | string
  sent_at: string
}

export interface SendLog {
  id: number
  book_id: number
  book_title: string
  library_id: number
  kindle_target_id: number | null
  target_name: string | null
  recipient: string | null
  sent_at: string
  file_size_bytes: number | null
  status: SendStatus | string
  error_message: string | null
  compressed: boolean
  job_id: number | null
}

export interface SendLogPage {
  items: SendLog[]
  total: number
}

export interface LibraryBrief {
  id: number
  name: string
  slug: string
}

export interface KindleTarget {
  id: number
  name: string
  email: string
  created_at: string
  default_for: LibraryBrief[]
  last_send: SendLog | null
}

export interface KindleTargetInput {
  name: string
  email: string
}

export interface SendRequest {
  kindle_target_id?: number | null
  compress_if_needed?: boolean
}

export const CALIBRE_FORMATS = ['mobi', 'azw3', 'fb2', 'docx', 'rtf', 'txt'] as const

// --- Connection tests & Auth ----------------------------------------------------------------

export interface ConnectionTestResult {
  ok: boolean
  message: string
  latency_ms: number | null
  model: string | null
}

export interface AITestRequest extends AIProfilePatch {
  kind: AIKind
}

export type AuthMode = 'password' | 'none'

export interface AuthStatus {
  mode: AuthMode
  enabled: boolean
  setup_required: boolean
  authenticated: boolean
  locked_by_env: boolean
  password_set: boolean
}

export interface AuthSetupRequest {
  mode: AuthMode
  password?: string | null
}

export interface AuthSettingsUpdate {
  mode?: AuthMode | null
  current_password?: string | null
  new_password?: string | null
}

// --- Discover (SPEC §3.10) -----------------------------------------------------------------

export interface DiscoverSource {
  name: string
  label: string
  kind: 'wolnelektury' | 'gutenberg' | 'opds' | string
  enabled: boolean
  synced_at: string | null
  entry_count: number
  last_error: string | null
  /** Gutenberg only: the download mirror (null = www.gutenberg.org). */
  mirror_url: string | null
  /** OPDS only: the catalogue's address. */
  url: string | null
  syncing: boolean
  /** The last sync stopped at its page limit: only part of the catalogue is searchable. */
  partial: boolean
  /** OPDS catalogues can be removed; built-in sources only turned off. */
  removable: boolean
}

export interface DiscoverSourceCreate {
  url: string
  label?: string | null
}

export interface DiscoverSourcePatch {
  enabled?: boolean
  mirror_url?: string | null
}

export interface DiscoverResult {
  id: number
  source: string
  source_label: string
  source_id: string
  title: string
  author: string | null
  author_death_year: number | null
  language: string | null
  year: number | null
  subjects: string | null
  license: string | null
  cover_url: string | null
  cover_color: string | null
  formats: string[]
  url: string | null
  /** Public domain by US rules only: may still be protected in the EU (life + 70 years). */
  eu_note: boolean
  in_library_book_id: number | null
}

export interface DiscoverPage {
  items: DiscoverResult[]
  total: number
  /** Enabled sources whose catalogue has not been downloaded yet. */
  pending_sources: string[]
}

export interface DiscoverQuery {
  q: string
  library_id?: number
  source?: string[]
  language?: string
  limit?: number
  offset?: number
}

export interface DiscoverFetchRequest {
  library_id: number
  entry_id: number
  folder_id?: number | null
  format?: string
}

/** `result` of a `fetch` job (read through `Job.book_id` in the UI). */
export interface FetchResult {
  status: 'added' | 'skipped'
  book_id: number
  existing_book_id: number | null
  format: string
  downloaded_from: string
}

// --- Web clips (SPEC §3.11) -------------------------------------------------------------------

export interface ClipRequest {
  url: string
  /** Omitted: Settings › Web clips, else the first library. */
  library_id?: number | null
  folder_id?: number | null
  /** Clip again even though the library already holds this article. */
  again?: boolean
}

export interface ClipResponse {
  /** `queued`: a new clip job; `exists`: already in the library; `in_progress`: already on its way. */
  status: 'queued' | 'exists' | 'in_progress'
  job: JobDetail | null
  book_id: number | null
  library_id: number
  folder_id: number | null
}

/** `result` of a finished `clip` job (`JobDetail.result` is typed for `enrich`). */
export interface ClipResult {
  status: 'added' | 'skipped'
  book_id?: number | null
  existing_book_id?: number | null
  url: string
  title?: string
  selected_by?: 'ai' | 'readability'
  images_kept?: number
  images_failed?: number
}
