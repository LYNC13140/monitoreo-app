/**
 * 🛡️ GUARDIÁN DEL BOT · Monitoreo CNE 2027 (Google Apps Script, gratis, corre en Google aunque la PC esté apagada)
 *
 * Cada minuto mira si el bot de la PC está atendiendo. Si hay mensajes esperando más de 2½ minutos
 * (la PC está apagada, el programa cerrado o trabado, o la PC sin internet):
 *   • a cada persona que escribió le contesta UNA vez: el sistema no está respondiendo, por qué, y qué hacer;
 *   • a los administradores les avisa UNA vez por caída, con el motivo.
 * Cuando la PC vuelve, el guardián se queda quieto solo (la PC sigue atendiendo como siempre).
 *
 * El TOKEN del bot NO va escrito aquí: se guarda en «Propiedades del script» (privado, solo en su cuenta de Google).
 *   TOKEN   = el token del bot (el mismo de Configuración del Monitoreo)
 *   ADMINS  = chat id de los administradores separados por coma (ej. 123456789)
 */
var RELAYS = ['https://ntfy.envs.net', 'https://ntfy.adminforge.de', 'https://ntfy.hostux.net', 'https://ntfy.mzte.de', 'https://ntfy.projectsegfau.lt'];
var ESPERA_SEG = 150;        // un mensaje sin atender más de 2½ min = la PC no está atendiendo
var LATIDO_SEG = 180;        // la PC deja su «latido» cada minuto en los servidores de paso
var REPETIR_SEG = 15 * 60;   // a la misma persona se le repite el aviso máximo cada 15 min
var ZONA = 'America/Guayaquil';

function P() { return PropertiesService.getScriptProperties(); }
function tg(m, d) {
  var r = UrlFetchApp.fetch('https://api.telegram.org/bot' + P().getProperty('TOKEN') + '/' + m,
    {method: 'post', contentType: 'application/json', payload: JSON.stringify(d || {}), muteHttpExceptions: true});
  var j = {}; try { j = JSON.parse(r.getContentText()); } catch (e) {}
  return j;
}
function hora(t) { return Utilities.formatDate(new Date(t * 1000), ZONA, 'HH:mm'); }
function hex(b) { return b.map(function (x) { return ('0' + (x & 255).toString(16)).slice(-2); }).join(''); }

// mismo «latido» que publica la PC (servidores de paso): devuelve el último segundo en que la PC dio señal, o 0
function ultimoLatido() {
  var tok = P().getProperty('TOKEN'), ult = 0;
  var k = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, 'canal|' + tok, Utilities.Charset.UTF_8);
  [0, -1].forEach(function (dd) {
    var dia = Utilities.formatDate(new Date(Date.now() + dd * 864e5), ZONA, 'yyyy-MM-dd');
    var tema = 'cne' + hex(Utilities.computeHmacSignature(Utilities.MacAlgorithm.HMAC_SHA_256,
      Utilities.newBlob('latido||' + dia).getBytes(), k)).slice(0, 30);
    for (var i = 0; i < RELAYS.length && !ult; i++) {
      try {
        var r = UrlFetchApp.fetch(RELAYS[i] + '/' + tema + '/json?poll=1&since=10m', {muteHttpExceptions: true});
        if (r.getResponseCode() !== 200) continue;
        r.getContentText().split('\n').forEach(function (l) {
          try { var j = JSON.parse(l); if (j.event === 'message') ult = Math.max(ult, parseInt(j.message, 10) || j.time || 0); } catch (e) {}
        });
      } catch (e) {}
    }
  });
  return ult;
}

function vigilar() {
  var p = P(); if (!p.getProperty('TOKEN')) throw new Error('Falta TOKEN en Propiedades del script');
  var info = tg('getWebhookInfo').result || {};
  var ahora = Math.floor(Date.now() / 1000);
  if (!info.pending_update_count) { p.deleteProperty('caida'); return; }          // nada esperando: la PC está atendiendo
  var res = tg('getUpdates', {timeout: 0, limit: 100});
  if (!res.ok) return;                                                              // la PC está leyendo justo ahora (409): todo bien
  var ups = res.result || [];
  var fechas = ups.map(function (u) { return (u.message || u.edited_message || {}).date; }).filter(Boolean);
  if (!fechas.length || ahora - Math.min.apply(null, fechas) < ESPERA_SEG) return; // lo están atendiendo (son recientes)

  var lat = ultimoLatido();
  var motivo = lat && ahora - lat < LATIDO_SEG
    ? 'el programa del monitoreo está abierto pero <b>trabado</b> (no está leyendo los mensajes)'
    : 'la PC del monitoreo <b>no da señal</b>' + (lat ? ' desde las ' + hora(lat) : '') + ': está apagada, el programa cerrado o la PC sin internet';
  var motivoGente = lat && ahora - lat < LATIDO_SEG ? 'el sistema está trabado' : 'la PC del monitoreo está apagada o sin internet';

  var avisados = JSON.parse(p.getProperty('avisados') || '{}');
  ups.forEach(function (u) {
    var m = u.message || u.edited_message, q = u.callback_query;
    var chat = m ? m.chat.id : (q && q.message ? q.message.chat.id : null);
    if (q) { try { tg('answerCallbackQuery', {callback_query_id: q.id, show_alert: true,
      text: '⚠️ El sistema de monitoreo NO está respondiendo ahora (' + motivoGente + '). Intente en unos minutos.'}); } catch (e) {} }
    if (!chat || (m && m.chat.type !== 'private') || ahora - (avisados[chat] || 0) < REPETIR_SEG) return;
    avisados[chat] = ahora;
    tg('sendMessage', {chat_id: chat, parse_mode: 'HTML', text:
      '⚠️ <b>El sistema de Monitoreo CNE no está respondiendo en este momento.</b>\n' +
      'Motivo: ' + motivoGente + '.\n\n' +
      '📩 Su mensaje' + (m && m.date ? ' de las ' + hora(m.date) : '') + ' <b>NO se procesó</b>.\n' +
      '👉 Vuelva a intentar en unos minutos (escriba <b>reiniciar</b>).\n' +
      '📞 Si es urgente, llame a su supervisor.\n\n' +
      '<i>Si usa la app: lo que guarde ahí se envía solo cuando el sistema vuelva.</i>'});
  });
  for (var c in avisados) if (ahora - avisados[c] > 86400) delete avisados[c];
  p.setProperty('avisados', JSON.stringify(avisados));
  tg('getUpdates', {offset: ups[ups.length - 1].update_id + 1, timeout: 0, limit: 1});   // ya se contestaron: se sacan de la fila

  if (!p.getProperty('caida')) {                                                    // a los administradores, una vez por caída
    p.setProperty('caida', String(ahora));
    (p.getProperty('ADMINS') || '').split(',').map(function (s) { return s.trim(); }).filter(Boolean).forEach(function (a) {
      tg('sendMessage', {chat_id: a, parse_mode: 'HTML', text:
        '🚨 <b>EL BOT DEL MONITOREO NO ESTÁ ATENDIENDO</b> (' + hora(ahora) + ')\n' +
        'Motivo: ' + motivo + '.\n' +
        'Hay ' + ups.length + ' mensaje(s) esperando; ya se les avisó a las personas.\n\n' +
        '👉 Revise la PC: que esté prendida, con internet y con la ventana negra del Monitoreo abierta ' +
        '(si está trabada, ciérrela y abra INSTALAR_Y_INICIAR.bat).'});
    });
  }
}

// Ejecutar UNA vez a mano para dejar el reloj de cada minuto.
function instalar() {
  ScriptApp.getProjectTriggers().forEach(function (t) { ScriptApp.deleteTrigger(t); });
  ScriptApp.newTrigger('vigilar').timeBased().everyMinutes(1).create();
  var me = tg('getMe');
  Logger.log(me.ok ? '✅ Guardián instalado para @' + me.result.username + ' · latido de la PC: ' + (ultimoLatido() ? 'visto' : 'NO visto (¿PC apagada?)')
                   : '⛔ El TOKEN no funciona: ' + JSON.stringify(me));
}
