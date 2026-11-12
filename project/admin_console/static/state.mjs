export class ViewState {
  constructor() { this.project = ''; this.generation = 0; }
  select(project) { this.project = project; this.generation++; }
  ticket() { return this.generation; }
  accept(ticket) { return ticket === this.generation; }
}
export const canCancel = status => ['queued', 'preflight', 'running'].includes(status);
