import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import EvidenceView from './EvidenceView'
import { ISO, UUID, UUID_B, stubRoutes } from '../test-utils'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const BLOCK_ID = 'abcd1234-abcd-4abcd-8abcd-abcd1234abcd'

function inspector(overrides: {
  noTranslation?: boolean
  noAlignment?: boolean
  noWarnings?: boolean
  noClaims?: boolean
  noRunMeta?: boolean
  nullRunMeta?: boolean
  noDates?: boolean
} = {}) {
  const o = {
    noTranslation: false,
    noAlignment: false,
    noWarnings: false,
    noClaims: false,
    noRunMeta: false,
    nullRunMeta: false,
    noDates: false,
    ...overrides,
  }
  return {
    block: {
      id: BLOCK_ID,
      kind: 'paragraph',
      original_text: 'བོད་ཀྱི་ལོ་རྒྱུས་',
      language: 'bo',
      locator: { section: 2, index: 0 },
      ordinal: 7,
    },
    source: {
      document_id: UUID,
      title: 'A Source Document',
      stable_key: 'src:doc:42',
      version_raw_digest: '0123456789abcdef',
      source_published_at: o.noDates ? null : ISO,
      source_modified_at: o.noDates ? null : ISO,
    },
    translations: o.noTranslation
      ? []
      : [
          {
            translation_run_id: UUID,
            english_text: 'History of Tibet',
            status: 'complete',
            run: o.noRunMeta
              ? null
              : o.nullRunMeta
                ? {
                    provider: null,
                    model_revision: null,
                    prompt_version: null,
                    glossary_version: null,
                    status: null,
                  }
                : {
                    provider: 'llama.cpp',
                    model_revision: 'rev-3',
                    prompt_version: 'p2',
                    glossary_version: 'g1',
                    status: 'complete',
                  },
          },
        ],
    alignment: o.noAlignment
      ? []
      : [
          {
            original_ref: { ord: 7 },
            translated_ref: { ord: 7 },
            run_id: UUID,
          },
        ],
    validation_warnings: o.noWarnings
      ? []
      : [
          {
            severity: 'warn',
            issue_type: 'low_confidence',
            affected_spans: ['0:12'],
            review_decision: { decision: 'accepted' },
            run_id: UUID,
          },
        ],
    extracted_claims: o.noClaims
      ? []
      : [
          {
            claim_id: UUID_B,
            claim_family: 'historical',
            subject: 'Tibet',
            predicate: 'has',
            typed_object: 'History',
            qualifiers: {},
            applicability: null,
            stance: 'assertive',
            span: 'History of Tibet',
            current_status: 'candidate',
            review_decisions: [
              {
                status: 'candidate',
                reason: 'initial extraction',
                actor: UUID,
                created_at: ISO,
              },
            ],
          },
        ],
  }
}

function submitBlockId(id: string) {
  const input = screen.getByLabelText(/content block id/i)
  fireEvent.change(input, { target: { value: id } })
  const form = screen.getByRole('button', { name: /inspect/i }).closest('form')
  if (!form) throw new Error('form not found')
  fireEvent.submit(form)
}

describe('EvidenceView', () => {
  it('starts in the empty state until a block id is submitted', () => {
    stubRoutes({})
    render(<EvidenceView workspaceId="ws" token="t" />)
    expect(
      screen.getByText('Enter a content block ID to inspect its evidence record.'),
    ).toBeTruthy()
    // The Inspect button is disabled with an empty id.
    expect((screen.getByRole('button', { name: /inspect/i }) as HTMLButtonElement).disabled)
      .toBe(true)
  })

  it('renders every section of a full evidence record', async () => {
    stubRoutes({ [`/evidence/${BLOCK_ID}`]: { payload: inspector() } })
    render(<EvidenceView workspaceId="ws" token="t" />)
    submitBlockId(BLOCK_ID)
    // Original passage
    await waitFor(() =>
      expect(screen.getByText('History of Tibet')).toBeTruthy(),
    )
    expect(screen.getByText(/paragraph · ordinal 7/)).toBeTruthy()
    // Source
    expect(screen.getByText('A Source Document')).toBeTruthy()
    expect(screen.getByText('src:doc:42')).toBeTruthy()
    // Translation run metadata
    expect(screen.getByText('llama.cpp · rev-3 · p2 · g1')).toBeTruthy()
    // Alignment
    expect(screen.getByText(/↔/)).toBeTruthy()
    // Warnings + decision
    expect(screen.getByText('low_confidence')).toBeTruthy()
    expect(screen.getByText(/decision: /)).toBeTruthy()
    // Extracted claim
    expect(screen.getByText('Tibet has')).toBeTruthy()
    expect(screen.getByText(/assertive/)).toBeTruthy()
    expect(screen.getAllByText(/candidate/).length).toBeGreaterThan(0)
    // Review decision list (the reason renders as " — initial extraction").
    expect(screen.getByText(/initial extraction/)).toBeTruthy()
  })

  it('renders empty-state labels for missing sub-collections', async () => {
    stubRoutes({
      [`/evidence/${BLOCK_ID}`]: {
        payload: inspector({
          noTranslation: true,
          noAlignment: true,
          noWarnings: true,
          noClaims: true,
        }),
      },
    })
    render(<EvidenceView workspaceId="ws" token="t" />)
    submitBlockId(BLOCK_ID)
    await waitFor(() =>
      expect(screen.getByText('No translations for this block.')).toBeTruthy(),
    )
    expect(screen.getByText('No alignment spans touch this block.')).toBeTruthy()
    expect(screen.getByText('No warnings.')).toBeTruthy()
    expect(screen.getByText('No claims extracted from this block.')).toBeTruthy()
  })

  it('handles a translation with null run metadata and source without dates', async () => {
    stubRoutes({
      [`/evidence/${BLOCK_ID}`]: {
        payload: inspector({ nullRunMeta: true, noDates: true }),
      },
    })
    render(<EvidenceView workspaceId="ws" token="t" />)
    submitBlockId(BLOCK_ID)
    await waitFor(() =>
      expect(screen.getByText('History of Tibet')).toBeTruthy(),
    )
    expect(screen.getByText('no run metadata')).toBeTruthy()
    // Missing dates are omitted entirely.
    expect(screen.queryByText('Published')).toBeNull()
  })

  it('renders the not-found state when the block does not exist', async () => {
    stubRoutes({ [`/evidence/${BLOCK_ID}`]: { status: 404 } })
    render(<EvidenceView workspaceId="ws" token="t" />)
    submitBlockId(BLOCK_ID)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('workspace not found'),
    )
  })

  it('renders the auth-denied state with a retry that re-fetches', async () => {
    stubRoutes({
      [`/evidence/${BLOCK_ID}`]: { status: 403, detail: 'evidence:read required' },
    })
    render(<EvidenceView workspaceId="ws" token="t" />)
    submitBlockId(BLOCK_ID)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Access denied (HTTP 403)'),
    )
    expect(screen.getByRole('alert').textContent).toContain('evidence:read required')
    const fetchMock = vi.mocked(fetch)
    fetchMock.mockClear()
    fireEvent.click(screen.getByRole('button', { name: /inspect again/i }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))
  })
})
