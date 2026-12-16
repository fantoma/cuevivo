#!/bin/sh
# Prova del telecomando di Impress fuori da Cuevivo.
# Uso: sh prova_telecomando_impress.sh presentazione.odp   (o .pptx)
# Chiudi Cuevivo prima di lanciarla. Alla fine chiude la presentazione da sola.
F="$1"
[ -f "$F" ] || { echo "Indica il file della presentazione"; exit 1; }
echo "== LibreOffice: $(command -v soffice) — $(soffice --version 2>/dev/null | head -1)"
echo "== Sessione: $XDG_SESSION_TYPE"
echo "== LibreOffice già aperti:"
ps -eo pid,args | grep "[s]office" || echo "   nessuno"
echo "== Porta 1599 prima della prova:"
ss -ltnp 2>/dev/null | grep 1599 || echo "   libera"
P=$(mktemp -d /tmp/prova-impress-XXXX)
mkdir -p "$P/user"
cat > "$P/user/registrymodifications.xcu" <<XCU
<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Impress/Misc/Start"><prop oor:name="EnableSdremote" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Impress/Misc/Start"><prop oor:name="EnablePresenterScreen" oor:op="fuse"><value>false</value></prop></item>
<item oor:path="/org.openoffice.Office.Security/Net"><prop oor:name="AllowInsecureImpressRemoteWiFi" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Impress/Misc/AuthorisedRemotes"><node oor:name="Prova" oor:op="replace"><prop oor:name="PIN" oor:op="fuse"><value>1234</value></prop></node></item>
<item oor:path="/org.openoffice.Office.Common/Misc"><prop oor:name="FirstRun" oor:op="fuse"><value>false</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Misc"><prop oor:name="ShowTipOfTheDay" oor:op="fuse"><value>false</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Misc"><prop oor:name="UseLocking" oor:op="fuse"><value>false</value></prop></item>
</oor:items>
XCU
echo "== Avvio della presentazione con un profilo di prova ($P)…"
soffice "-env:UserInstallation=file://$P" --nologo --norestore --nolockcheck --view --show "$F" >"$P/log.txt" 2>&1 &
sleep 12
echo "== Porta 1599 con la presentazione aperta:"
ss -ltnp 2>/dev/null | grep 1599 || echo "   NON in ascolto"
python3 - <<'PY'
import socket, time
try:
    s = socket.create_connection(("127.0.0.1", 1599), timeout=3)
except OSError as e:
    print("== Collegamento: non riuscito:", e); raise SystemExit
s.sendall(b"LO_SERVER_CLIENT_PAIR\nProva\n1234\n\n"); s.settimeout(1); buf = b""
end = time.time() + 3
while time.time() < end:
    try: buf += s.recv(65536)
    except socket.timeout: pass
print("== Risposta:", [m.split(b"\n")[0].decode() for m in buf.split(b"\n\n") if m][:6])
s.sendall(b"transition_next\n\n"); time.sleep(1.5)
s.sendall(b"presentation_stop\n\n"); s.close()
PY
sleep 2
pkill -f "UserInstallation=file://$P" 2>/dev/null
echo "== Messaggi di LibreOffice:"; tail -5 "$P/log.txt"
rm -rf "$P"
