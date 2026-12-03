export class ViewState {
  constructor() { this.project = ''; this.generation = 0; this.jobs = new Map(); }
  select(project) { this.project = project; this.generation++; this.jobs.clear(); }
  ticket() { return this.generation; }
  accept(ticket) { return ticket === this.generation; }
  mergeJobs(jobs) { for (const job of jobs) this.jobs.set(job.id, job); return [...this.jobs.values()].sort((a,b)=>b.sequence-a.sequence); }
}
export const canCancel = status => ['queued', 'preflight', 'running'].includes(status);
