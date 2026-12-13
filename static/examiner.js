export function examinerState() {
  return {
    evaluations: [],
    evalRubrics: {},
    evalForms: {},
  };
}

export const examinerMethods = {
  ensureEvalForm(bookingId) {
    if (!this.evalForms[bookingId]) {
      this.evalForms[bookingId] = { total_marks: '', scores: {}, remarks: '' };
    }
    return this.evalForms[bookingId];
  },
  async addSlot() {
    try {
      await this.api('/api/examiner/slots', { method: 'POST', body: JSON.stringify(this.form) });
      this.form = {};
      this.notice = 'Slot created';
      await this.refresh();
    } catch (e) { this.error = e.message; }
  },
  async editSlot(s) {
    const date = prompt('Slot date (YYYY-MM-DD)', s.exam_date); if (!date) return;
    const start = prompt('Start time (HH:MM)', s.start_time); if (!start) return;
    const end = prompt('End time (HH:MM)', s.end_time); if (!end) return;
    const cap = prompt('Maximum capacity', s.max_capacity);
    try {
      await this.api(`/api/examiner/slots/${s.id}`, {
        method: 'PUT',
        body: JSON.stringify({ exam_date: date, start_time: start, end_time: end, max_capacity: Number(cap), meeting_link: s.meeting_link }),
      });
      await this.refresh();
    } catch (e) { this.error = e.message; }
  },
  async deleteSlot(s) {
    if (!confirm('Cancel this slot?')) return;
    try { await this.api(`/api/examiner/slots/${s.id}`, { method: 'DELETE' }); await this.refresh(); }
    catch (e) { this.error = e.message; }
  },
  async loadRubricForEvaluation(ev) {
    try {
      this.ensureEvalForm(ev.booking_id);
      const data = await this.api(`/api/examinations/${ev.examination_id}/rubrics`);
      this.evalRubrics[ev.booking_id] = data.rubrics;
    } catch (e) { this.error = e.message; }
  },
  async submitEvaluation(ev) {
    try {
      const f = this.ensureEvalForm(ev.booking_id);
      const rubrics = this.evalRubrics[ev.booking_id] || [];
      const payload = {
        remarks: f.remarks || '',
        ...(rubrics.length ? { scores: f.scores } : { total_marks: Number(f.total_marks) }),
      };
      await this.api(`/api/examiner/evaluations/${ev.booking_id}`, { method: 'POST', body: JSON.stringify(payload) });
      this.notice = 'Evaluation submitted';
      delete this.evalForms[ev.booking_id];
      await this.refresh();
    } catch (e) { this.error = e.message; }
  },
  async completeBooking(b) {
    try {
      await this.api(`/api/examiner/bookings/${b.booking_id}/complete`, { method: 'POST', body: '{}' });
      this.notice = 'Booking marked completed';
      await this.refresh();
    } catch (e) { this.error = e.message; }
  },
  async completeExam(e) {
    try {
      await this.api(`/api/examiner/examinations/${e.id}/complete`, { method: 'POST', body: '{}' });
      this.notice = 'Examination marked completed';
      await this.refresh();
    } catch (x) { this.error = x.message; }
  },
};
