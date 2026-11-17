/* Page-side hints only. The receiving API validates every query and save again. */
(function (global) {
  'use strict';
  var INVALID = '未识别出快递单号，请对准运单条码重扫，或输入面单上的快递单号。';
  function parse(raw) {
    var value = String(raw || '').trim();
    if (value.indexOf('MMM=') === 0) {
      if (value.length > 512 || !/^MMM=\{[\s\S]*\}$/.test(value)) throw new Error(INVALID);
      var body = value.slice(5, -1), fields = {}, cursor = 0;
      var field = /\s*(['"])(k[1235])\1\s*:\s*(['"])([A-Za-z0-9]*)\3\s*(,|$)/g;
      var match;
      while ((match = field.exec(body))) {
        if (match.index !== cursor || Object.prototype.hasOwnProperty.call(fields, match[2])) throw new Error(INVALID);
        fields[match[2]] = match[4]; cursor = field.lastIndex;
        if (match[5] === ',' && cursor === body.length) throw new Error(INVALID);
      }
      if (cursor !== body.length || Object.keys(fields).length !== 4
          || !/^S[A-Za-z0-9]+$/.test(fields.k1 || '') || !/^S[A-Za-z0-9]+$/.test(fields.k2 || '')
          || !/^S\d{11,17}$/.test(fields.k5 || '')) throw new Error(INVALID);
      return {number:fields.k5, kind:'child', raw:value};
    }
    if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(value) || /^(NULL|NONE)$/i.test(value)) throw new Error(INVALID);
    return {number:value, kind:'plain', raw:value};
  }
  function choose(candidates) {
    var parsed = [], seen = {};
    (candidates || []).forEach(function (candidate) {
      var raw = String(candidate.raw || '').trim(), code;
      try { code = parse(raw); }
      catch (error) { if (raw.indexOf('MMM=') === 0) throw error; return; }
      if (!Object.prototype.hasOwnProperty.call(seen, code.number)) {
        seen[code.number] = parsed.length; parsed.push(code);
      } else if (code.kind === 'child') parsed[seen[code.number]] = code;
    });
    var children = parsed.filter(function (code) { return code.kind === 'child'; });
    var choices = children.length ? children : parsed;
    if (choices.length !== 1) throw new Error(choices.length
      ? '识别到多个号码，请对准当前这箱的运单条码重扫，或手动输入。' : INVALID);
    return choices[0];
  }
  function blocked(result) {
    return ['family', 'needs_identity_confirmation', 'needs_confirmation'].indexOf(result.identity_status) >= 0;
  }
  global.MWWaybill = {parse:parse, choose:choose, blocked:blocked};
})(typeof window === 'undefined' ? globalThis : window);
