/** The manual panel has no recipient input. CRM requires an explicit recipient. */
export const TASK_TYPES = [
  ['coding', 'Coding'],
  ['research', 'Research'],
  ['deployment', 'Deployment'],
  ['puppeteer', 'Coordinate agents'],
  ['meeting', 'Meeting'],
] as const;

export type OfficeTaskType = (typeof TASK_TYPES)[number][0];
