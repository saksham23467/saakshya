/** The four review steps a case moves through, in order. */
export const CASE_STEPS = [
  { step: 1, label: 'Documents' },
  { step: 2, label: 'Review fields' },
  { step: 3, label: 'Policy & sizing' },
  { step: 4, label: 'IC note & sign-off' },
] as const

/** The case workspace tabs, in order. `step` places a tab under one of CASE_STEPS (0: the
 * overview, which sits before the steps). */
export const CASE_TABS = [
  { path: 'dashboard', label: 'Overview', step: 0 },
  { path: 'documents', label: 'Documents', step: 1 },
  { path: 'fields', label: 'Fields', step: 2 },
  { path: 'conflicts', label: 'Conflicts', step: 2 },
  { path: 'metrics', label: 'Calculations', step: 3 },
  { path: 'policy', label: 'Policy & sizing', step: 3 },
  { path: 'note', label: 'IC note', step: 4 },
  { path: 'outputs', label: 'Versions & sign-off', step: 4 },
  { path: 'audit', label: 'Audit trail', step: 4 },
] as const
