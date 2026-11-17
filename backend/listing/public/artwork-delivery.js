(function (root) {
  const escape = value => String(value).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  function inputValue(value) {
    const raw = String(value || '').trim();
    return /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}/.test(raw) ? raw.slice(0, 16).replace(' ', 'T') : '';
  }
  function markup(item, members) {
    const all = [item, ...(members || item?.familyMembers || [])];
    const values = [...new Set(all.map(row => inputValue(row?.dueAt)).filter(Boolean))].sort();
    const value = values[0];
    return `<div class="aw-delivery-time"><strong>最晚交付</strong>${value
      ? `<time datetime="${escape(value)}" title="北京时间">${escape(value.replace('T', ' '))}</time>${values.length > 1 ? '<span>组内最早</span>' : ''}`
      : '<span>运营未填写</span>'}</div>`;
  }
  const api = { inputValue, markup, readGroup: (id, request) => request(`/artwork-delivery-deadline?groupId=${Number(id)}`) };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.ArtworkDelivery = api;
})(typeof window !== 'undefined' ? window : globalThis);
