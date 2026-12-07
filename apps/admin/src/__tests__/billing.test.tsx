import { render, screen, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import BillingPage from '../app/billing/page';

// As GET /api/v1/billing/status returns it when Dhanam answers.
const mockBillingStatus = {
  tier: 'professional',
  is_active: true,
  daily_limit: 5000,
};

// As GET /api/v1/billing/status returns it when Dhanam is unreachable.
const mockBillingStatusFallback = {
  tier: 'starter',
  is_active: true,
  message: 'Billing service temporarily unavailable; showing cached tier',
  daily_limit: null,
};

// As GET /api/v1/billing/tokens returns it.
const mockTokenUsage = {
  daily_limit: 50000,
  used: 12500,
  remaining: 37500,
  reset_at: '2026-12-08T00:00:00Z',
};

function mockBillingFetch(billingStatus: object = mockBillingStatus) {
  vi.spyOn(global, 'fetch').mockImplementation((url) => {
    const urlStr = typeof url === 'string' ? url : url.toString();

    if (urlStr.includes('/api/v1/billing/status')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve(billingStatus),
      } as Response);
    }
    if (urlStr.includes('/api/v1/billing/tokens')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve(mockTokenUsage),
      } as Response);
    }

    return Promise.resolve({
      ok: true,
      json: () => Promise.resolve({}),
    } as Response);
  });
}

describe('BillingPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows loading state initially', () => {
    vi.spyOn(global, 'fetch').mockImplementation(
      () => new Promise(() => {}),
    );

    render(<BillingPage />);
    expect(screen.getByText('Loading billing data...')).toBeInTheDocument();
  });

  it('renders the page heading', async () => {
    mockBillingFetch();
    render(<BillingPage />);

    await waitFor(() => {
      expect(screen.getByText(/Billing/)).toBeInTheDocument();
    });

    expect(
      screen.getByText('Subscription tier and compute token usage'),
    ).toBeInTheDocument();
  });

  it('displays subscription tier name', async () => {
    mockBillingFetch();
    render(<BillingPage />);

    await waitFor(() => {
      expect(screen.getByText('professional')).toBeInTheDocument();
    });

    expect(screen.getByText('Subscription Tier')).toBeInTheDocument();
  });

  it('shows the tier daily limit from billing status', async () => {
    mockBillingFetch();
    render(<BillingPage />);

    await waitFor(() => {
      expect(screen.getByText('Daily limit: 5,000 tokens')).toBeInTheDocument();
    });
  });

  it('drops the limit line instead of a dash when the limit is unknown', async () => {
    mockBillingFetch(mockBillingStatusFallback);
    render(<BillingPage />);

    await waitFor(() => {
      expect(screen.getByText('starter')).toBeInTheDocument();
    });

    expect(screen.queryByText(/Daily limit:/)).not.toBeInTheDocument();
  });

  it('displays token usage with progress bar', async () => {
    mockBillingFetch();
    render(<BillingPage />);

    await waitFor(() => {
      expect(screen.getByText('Daily Token Usage')).toBeInTheDocument();
    });

    expect(screen.getByText('12,500')).toBeInTheDocument();
    expect(screen.getByText(/37,500 tokens remaining today/)).toBeInTheDocument();
  });

  it('renders the Manage Subscription link', async () => {
    mockBillingFetch();
    render(<BillingPage />);

    await waitFor(() => {
      expect(screen.getByText('Manage Subscription')).toBeInTheDocument();
    });
  });

  it('shows error message when fetch fails', async () => {
    vi.spyOn(global, 'fetch').mockRejectedValue(
      new Error('Billing service down'),
    );

    render(<BillingPage />);

    await waitFor(() => {
      expect(
        screen.getByText(/Billing service down/),
      ).toBeInTheDocument();
    });
  });
});
