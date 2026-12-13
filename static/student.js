export function studentState() {
  return {
    results: [],
    items: [],
    examTypeFilter: '',
  };
}

export const studentMethods = {
  async book(s) {
    try {
      await this.api('/api/student/bookings', { method: 'POST', body: JSON.stringify({ slot_id: s.id }) });
      this.notice = 'Slot booked successfully';
      await this.refresh();
    } catch (e) { this.error = e.message; }
  },
  async cancel(b) {
    if (!confirm('Cancel this booking?')) return;
    try { await this.api(`/api/student/bookings/${b.booking_id}/cancel`, { method: 'POST', body: '{}' }); await this.refresh(); }
    catch (e) { this.error = e.message; }
  },
  async exportCsv() {
    try {
      const d = await this.api('/api/student/exports', { method: 'POST', body: '{}' });
      this.notice = `${d.message} Monitoring export status...`;
      this.pollExportCompletion();
    } catch (e) { this.error = e.message; }
  },
  pollExportCompletion() {
    let attempts = 0;
    const timer = setInterval(async () => {
      attempts += 1;
      try {
        const res = await this.api('/api/student/exports');
        this.items = res.jobs;
        const latest = res.jobs[0];
        if (latest && latest.status === 'Completed') {
          this.notice = `CSV export #${latest.id} is ready in Export jobs.`;
          clearInterval(timer);
        } else if ((latest && latest.status === 'Failed') || attempts >= 15) {
          clearInterval(timer);
        }
      } catch (_) { clearInterval(timer); }
    }, 2000);
  },
  async jobs() {
    try { this.items = (await this.api('/api/student/exports')).jobs; this.page = 'jobs'; }
    catch (e) { this.error = e.message; }
  },
};
