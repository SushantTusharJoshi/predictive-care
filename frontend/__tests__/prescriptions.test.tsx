import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { RxClassify } from '../app/prescriptions/RxClassify';

// Stage B2 prescription check: upload checks run before any request, the image is sent as the request body with
// its own type, and the result (label, confidence, reasons, fields) shows with the synthetic disclaimer.

const RESULT = {
  label: 'unsafe_dose', confidence: 0.87, abstained: false, provider: 'local',
  reasons: ['6000 mg/day is above the illustrative maximum of 3600 mg/day for gabapentin'],
  fields: { drug_name: 'gabapentin', strength: '300 mg', dose: '10 tablets', route: 'oral', frequency: 'twice_daily',
    quantity: 600, refills: 0, date: '2026-10-02', allergies: 'NKDA', prescriber: null },
};

function mockFetch(status: number, body: unknown) {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function choose(file: File) {
  fireEvent.change(screen.getByLabelText('Prescription image'), { target: { files: [file] } });
}

const png = (bytes = 10) => new File([new Uint8Array(bytes)], 'rx.png', { type: 'image/png' });

describe('prescription check page', () => {
  it('shows the disclaimer before anything is uploaded', () => {
    render(<RxClassify />);
    expect(screen.getByTestId('rx-disclaimer').textContent).toContain('Synthetic prescriptions only');
    expect(screen.getByTestId('rx-disclaimer').textContent).toContain('not clinical guidance');
  });

  it('sends the image as the body and shows label, confidence, reasons and fields', async () => {
    const fetchMock = mockFetch(200, RESULT);
    localStorage.setItem('token', 'test-token');
    render(<RxClassify />);
    const file = png();
    choose(file);
    fireEvent.click(screen.getByRole('button', { name: 'Classify' }));

    await waitFor(() => expect(screen.getByTestId('rx-label').textContent).toBe('Unsafe dose'));
    expect(screen.getByTestId('rx-confidence').textContent).toBe('Confidence 87%');
    expect(screen.getByTestId('rx-reasons').textContent).toContain('above the illustrative maximum');
    expect(screen.getByRole('table', { name: 'Fields read' }).textContent).toContain('10 tablets');
    expect(screen.getByRole('table', { name: 'Fields read' }).textContent).toContain('not read');

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(new URL(url).pathname).toBe('/prescriptions/classify');
    expect(init.method).toBe('POST');
    expect(init.body).toBe(file);
    const headers = init.headers as Record<string, string>;
    expect(headers['Content-Type']).toBe('image/png');
    expect(headers['Authorization']).toBe('Bearer test-token');
  });

  it('explains an abstained answer', async () => {
    mockFetch(200, { ...RESULT, label: 'needs_clarification', confidence: 0.31, abstained: true,
      reasons: ['low confidence', 'the reader suggested valid: all checks passed'] });
    render(<RxClassify />);
    choose(png());
    fireEvent.click(screen.getByRole('button', { name: 'Classify' }));
    await waitFor(() => expect(screen.getByTestId('rx-label').textContent).toBe('Needs clarification'));
    expect(screen.getByRole('status').textContent).toContain('manual check');
    expect(screen.getByTestId('rx-reasons').textContent).toContain('low confidence');
  });

  it('shows a confident answer as the result, and a re-read one as needing a pharmacist with what to check', async () => {
    mockFetch(200, { ...RESULT, needs_review: false, review_reasons: [], rereads: [] });
    render(<RxClassify />);
    choose(png());
    fireEvent.click(screen.getByRole('button', { name: 'Classify' }));
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Result' })).toBeTruthy());
    expect(screen.queryByText("Needs a pharmacist's review")).toBeNull();

    mockFetch(200, { ...RESULT, label: 'valid', reasons: ['all checks passed'], needs_review: true, rereads: ['date'],
      review_reasons: ['The date was read two different ways (first read as "01/1-/2026"). Check the date written on the prescription.'] });
    fireEvent.click(screen.getByRole('button', { name: 'Classify' }));
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Suggested result, not yet confirmed' })).toBeTruthy());
    expect(screen.getByTestId('rx-label').textContent).toBe('Valid');
    expect(screen.getByRole('status').textContent).toContain("Needs a pharmacist's review");
    expect(screen.getByRole('status').textContent).toContain('Check the date written on the prescription');
    const dateRow = screen.getByRole('rowheader', { name: 'Date written' }).closest('tr')!;
    expect(dateRow.getAttribute('data-flagged')).toBe('true');
    expect(dateRow.textContent).toContain('Re-read: check this');
  });

  it('refuses other file types and files over 5 MB without calling the API', () => {
    const fetchMock = mockFetch(200, RESULT);
    render(<RxClassify />);
    choose(new File(['%PDF'], 'rx.pdf', { type: 'application/pdf' }));
    fireEvent.click(screen.getByRole('button', { name: 'Classify' }));
    expect(screen.getByRole('alert').textContent).toContain('Only PNG and JPEG');

    choose(png(5 * 1024 * 1024 + 1));
    fireEvent.click(screen.getByRole('button', { name: 'Classify' }));
    expect(screen.getByRole('alert').textContent).toContain('larger than 5 MB');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('asks for a file first', () => {
    const fetchMock = mockFetch(200, RESULT);
    render(<RxClassify />);
    fireEvent.click(screen.getByRole('button', { name: 'Classify' }));
    expect(screen.getByRole('alert').textContent).toContain('Choose a PNG or JPEG');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('shows the role message on 403 and the server checks on 415', async () => {
    mockFetch(403, { detail: 'Your role is not authorized for this action' });
    render(<RxClassify />);
    choose(png());
    fireEvent.click(screen.getByRole('button', { name: 'Classify' }));
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('not available for your role'));

    mockFetch(415, { detail: 'The file content is not the declared image type' });
    fireEvent.click(screen.getByRole('button', { name: 'Classify' }));
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('Only PNG and JPEG'));
  });
});
