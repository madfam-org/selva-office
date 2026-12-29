/** Office's supported manual tasks. Saved workflows have a separate entry point. */
export const TASK_TYPES = [
  ['coding', 'Coding'],
  ['research', 'Research'],
  ['crm', 'CRM'],
  ['deployment', 'Deployment'],
  ['puppeteer', 'Coordinate agents'],
  ['meeting', 'Meeting'],
] as const;

export type OfficeTaskType = (typeof TASK_TYPES)[number][0];
