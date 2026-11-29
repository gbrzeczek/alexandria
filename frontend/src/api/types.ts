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
}

export interface LibraryRef {
  library_id: number
  library_name: string
  library_slug: string
  book_id: number
}

export interface BookDetail extends Book {
  description: string | null
  notes: string | null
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
export type JobType = 'convert' | 'enrich' | 'send' | 'compress'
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
}

/** Omit a field to keep it; `null` or `''` clears it. */
export interface AIProfilePatch {
  base_url?: string | null
  model?: string | null
  api_key?: string | null
}

export interface SettingsPatch {
  ai?: Partial<Record<AIKind, AIProfilePatch>>
}

export const CALIBRE_FORMATS = ['mobi', 'azw3', 'fb2', 'docx', 'rtf', 'txt'] as const
