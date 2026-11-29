import { describe, expect, it } from 'vitest'
import type { BookDetail, Candidate } from '@/api'
import { candidateRows, defaultChecked, fold } from '../enrich'

const book = {
  id: 1,
  title: 'Lalka',
  author: 'Bolesław Prus',
  series: null,
  series_index: null,
  language: 'pl',
  isbn: null,
  published_year: 1890,
  publisher: null,
  description: 'Warszawa, lata 1878–1879.',
  has_cover: true,
  metadata_sources: { title: 'embedded', author: 'user', published_year: 'filename' },
  asset: { cover_source: 'generated' },
} as unknown as BookDetail

const candidate: Candidate = {
  provider: 'bn',
  provider_label: 'Biblioteka Narodowa',
  provider_id: '1',
  meta: {
    title: 'LALKA',
    author: 'Boleslaw Prus',
    publisher: 'Państwowy Instytut Wydawniczy',
    published_year: 1975,
    series: 'Biblioteka Klasyki',
    series_index: 12,
    isbn: '9788306024326',
    language: 'pl',
  },
  cover_url: 'https://covers.example/1.jpg',
  url: null,
  score: 0.97,
  note: null,
}

describe('enrich comparison', () => {
  it('folds Polish diacritics and case', () => {
    expect(fold('Żółć, Łódź!')).toBe('zolc lodz')
  })

  it('marks equal values as the same and preselects only gaps and weak sources', () => {
    const rows = candidateRows(book, candidate)
    const by = Object.fromEntries(rows.map((r) => [r.key, r]))
    expect(rows.map((r) => r.key)).toEqual([
      'title',
      'author',
      'series',
      'publisher',
      'published_year',
      'language',
      'isbn',
      'description',
      'cover',
    ])
    expect(by.title!.same).toBe(true)
    expect(by.author!.same).toBe(true)
    expect(by.series!.next).toBe('Biblioteka Klasyki, 12')
    expect(by.description!.next).toBeNull()
    const picked = rows.filter((r) => defaultChecked(book, r)).map((r) => r.key)
    expect(picked).toEqual(['series', 'publisher', 'published_year', 'isbn', 'cover'])
  })

  it('leaves values the operator typed alone by default', () => {
    const edited = { ...book, metadata_sources: { published_year: 'user' } } as unknown as BookDetail
    const year = candidateRows(edited, candidate).find((r) => r.key === 'published_year')!
    expect(defaultChecked(edited, year)).toBe(false)
  })
})
