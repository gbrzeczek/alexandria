// Mirrors backend/app/schemas. Keep in sync when the API changes.

export interface Library {
  id: number
  name: string
  slug: string
  default_kindle_target_id: number | null
  inbox_path: string | null
  created_at: string
  book_count: number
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
  conversion_status: ConversionStatus
  format: string
  has_cover: boolean
  /** Dominant colour of the cover, shown while it loads. */
  cover_color: string | null
  /** Cache key for the cover URL (`?v=`); changes whenever the cover does. */
  cover_version: string | null
  created_at: string
  updated_at: string
  last_sent_at: string | null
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
}

export interface BookPage {
  items: Book[]
  total: number
  page: number
  limit: number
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

export interface BulkRequest {
  book_ids: number[]
  action: BulkActionName
  folder_id?: number | null
  target_library_id?: number
  target_folder_id?: number | null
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
export type JobType = 'convert' | 'enrich' | 'cover' | 'writeback' | 'send' | 'compress'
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

export interface AppSettings {
  ai: Record<AIKind, AIProfile>
  metadata: MetadataSettings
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
}

export const CALIBRE_FORMATS = ['mobi', 'azw3', 'fb2', 'docx', 'rtf', 'txt'] as const
