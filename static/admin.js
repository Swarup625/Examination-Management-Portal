export function adminState() {
  return {
    examiners: [],
    rubrics: [],
    reports: null,
    people: [],
    selectedExam: null,
  };
}

export const adminMethods = {
  async saveCourse() {
    try {
      const url = this.editing ? `/api/admin/courses/${this.editing}` : '/api/admin/courses';
      await this.api(url, { method: this.editing ? 'PUT' : 'POST', body: JSON.stringify(this.form) });
      this.notice = 'Course saved';
      this.form = {};
      this.editing = null;
      await this.refresh();
    } catch (e) { this.error = e.message; }
  },
  editCourse(c) { this.form = { ...c }; this.editing = c.id; },
  async deleteCourse(c) {
    if (!confirm('Delete this course?')) return;
    try { await this.api(`/api/admin/courses/${c.id}`, { method: 'DELETE' }); await this.refresh(); }
    catch (e) { this.error = e.message; }
  },
  async saveExam() {
    try {
      this.form.examiner_ids = (this.form.examiner_ids || []).map(Number);
      const url = this.editing ? `/api/admin/examinations/${this.editing}` : '/api/admin/examinations';
      await this.api(url, { method: this.editing ? 'PUT' : 'POST', body: JSON.stringify(this.form) });
      this.notice = 'Examination saved';
      this.form = {};
      this.editing = null;
      await this.refresh();
    } catch (e) { this.error = e.message; }
  },
  async editExam(e) {
    try {
      const d = await this.api(`/api/admin/examinations/${e.id}/assignments`);
      this.form = { ...e, examiner_ids: d.examiner_ids };
      this.editing = e.id;
    } catch (err) { this.error = err.message; }
  },
  async statusExam(e, status) {
    try {
      await this.api(`/api/admin/examinations/${e.id}/timeline-action`, { method: 'POST', body: JSON.stringify({ status }) });
      this.notice = 'Examination status updated';
      await this.refresh();
    } catch (x) { this.error = x.message; }
  },
  async togglePerson(u) {
    try {
      await this.api(`/api/admin/users/${u.id}/status`, { method: 'PATCH', body: JSON.stringify({ is_active: !Boolean(u.is_active) }) });
      await this.refresh();
    } catch (e) { this.error = e.message; }
  },
  async loadExaminers() {
    try { this.examiners = (await this.api('/api/admin/examiners')).examiners; }
    catch (e) { this.error = e.message; }
  },
  async createExaminer() {
    try {
      await this.api('/api/admin/examiners', { method: 'POST', body: JSON.stringify(this.form) });
      this.form = {};
      this.notice = 'Examiner created';
      await this.loadExaminers();
    } catch (e) { this.error = e.message; }
  },
  async chooseExam(id) { this.selectedExam = id; this.page = 'rubrics'; await this.refresh(); },
  async addRubric() {
    try {
      await this.api(`/api/admin/examinations/${this.selectedExam}/rubrics`, { method: 'POST', body: JSON.stringify(this.form) });
      this.form = {};
      await this.refresh();
    } catch (e) { this.error = e.message; }
  },
  async editRubric(r) {
    const name = prompt('Criterion name', r.criterion_name); if (name === null) return;
    const marks = prompt('Maximum marks', r.max_marks); if (marks === null) return;
    const weight = prompt('Weightage', r.weightage); if (weight === null) return;
    try {
      await this.api(`/api/admin/rubrics/${r.id}`, {
        method: 'PUT',
        body: JSON.stringify({ criterion_name: name, max_marks: Number(marks), weightage: Number(weight), description: r.description }),
      });
      await this.refresh();
    } catch (e) { this.error = e.message; }
  },
  async deleteRubric(r) {
    if (!confirm('Delete this rubric criterion?')) return;
    try { await this.api(`/api/admin/rubrics/${r.id}`, { method: 'DELETE' }); await this.refresh(); }
    catch (e) { this.error = e.message; }
  },
  async publish(e) {
    if (!confirm('Publish results for this examination?')) return;
    try {
      await this.api(`/api/admin/examinations/${e.id}/publish`, { method: 'POST', body: '{}' });
      this.notice = 'Results published';
      await this.refresh();
    } catch (x) { this.error = x.message; }
  },
  async reschedule(b) {
    const id = prompt('Enter destination slot ID'); if (!id) return;
    try { await this.api(`/api/admin/bookings/${b.booking_id}/reschedule`, { method: 'POST', body: JSON.stringify({ slot_id: Number(id) }) }); await this.refresh(); }
    catch (e) { this.error = e.message; }
  },
  async reassign(b) {
    const id = prompt('Enter examiner user ID'); if (!id) return;
    try {
      await this.api(`/api/admin/bookings/${b.booking_id}/reassign`, { method: 'POST', body: JSON.stringify({ examiner_id: Number(id) }) });
      this.notice = 'Examiner reassigned';
      await this.refresh();
    } catch (e) { this.error = e.message; }
  },
};
