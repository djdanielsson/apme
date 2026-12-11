import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import type { ProjectOperationState } from '../hooks/useProjectOperationState';
import { OperationPanel, type OperationPanelProps } from './OperationPanel';

const processingAi: ProjectOperationState = {
  operation_id: 'op-1',
  project_id: 'project-1',
  scan_id: 'scan-1',
  started_at: '2026-12-11T00:00:00Z',
  scan_type: 'remediate',
  status: 'applying',
  progress: [],
  ai_triage_candidates: [{ rule_id: 'L001', message: 'Finding', file: 'a.yml' }],
};

const actions = {
  onApprove: vi.fn(),
  onCancel: vi.fn(),
  onCreatePR: vi.fn(),
  onDismiss: vi.fn(),
} satisfies Omit<OperationPanelProps, 'state'>;

it('shows AI processing during escalation and opens branch creation after applying fixes', () => {
  const { rerender } = render(
    <OperationPanel state={processingAi} {...actions} />,
  );
  expect(
    screen.getByRole('heading', { name: 'Processing AI review…' }),
  ).toBeVisible();

  const reviewingAi: ProjectOperationState = {
    ...processingAi,
    status: 'awaiting_approval',
    proposals: [
      { id: 'ai-1', rule_id: 'L001', file: 'a.yml', tier: 2, source: 'ai' },
    ],
  };
  rerender(<OperationPanel state={reviewingAi} {...actions} />);
  rerender(<OperationPanel state={processingAi} {...actions} />);
  expect(
    screen.getByRole('heading', { name: 'Applying approved fixes...' }),
  ).toBeVisible();

  const completed: ProjectOperationState = {
    ...processingAi,
    status: 'completed',
    result: {
      total_violations: 1,
      fixable: 0,
      ai_proposed: 1,
      ai_declined: 0,
      ai_accepted: 1,
      manual_review: 0,
      remediated_count: 1,
      fixed_violations: [],
      patches: [],
    },
  };
  rerender(<OperationPanel state={completed} {...actions} />);
  expect(
    screen.getByRole('heading', { name: 'Commit 1 remediated change' }),
  ).toBeVisible();
  expect(screen.getByRole('button', { name: 'Commit & open PR' })).toBeVisible();
  expect(screen.queryByText('AI applied')).not.toBeInTheDocument();
});
