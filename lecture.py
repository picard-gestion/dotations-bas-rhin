"""Programmation DETR/DSIL du Bas-Rhin. Lecture des publications de la préfecture."""
import datetime as dt
import hashlib
import http.client
import io
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from pathlib import Path

ROOT = 'https://www.bas-rhin.gouv.fr'
PAGE = ROOT + '/Actions-de-l-Etat/Collectivites-locales-Intercommunalite/Subventions-pour-l-investissement-public/DETR-et-DSIL/DETR-DSIL2'
AGENT = 'Dotations67'
TABLE = '{urn:oasis:names:tc:opendocument:xmlns:table:1.0}'
TEXT = '{urn:oasis:names:tc:opendocument:xmlns:text:1.0}'
ORGUE = re.compile(r'\borgues?\b', re.I)


def check(valid, error):
    if not valid:
        raise ValueError(error)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def get(url, rules=None):
    for attempt in range(2):
        try:
            return fetch(url, rules)
        except (http.client.RemoteDisconnected, TimeoutError, subprocess.CalledProcessError) as err:
            if attempt or isinstance(err, subprocess.CalledProcessError) and err.returncode not in (28, 52, 92):
                raise
            print('Connexion interrompue, nouvelle tentative dans une minute.', flush=True)
            time.sleep(60)


def fetch(url, rules):
    check(url.startswith(ROOT + '/'), 'Source inattendue')
    if rules is not None:
        check(rules.can_fetch(AGENT, url), 'Accès restreint')
        if sys.platform == 'linux':
            # Négociation HTTP/2 avec le serveur public, sans suivre les redirections.
            raw = subprocess.check_output([
                'curl', '--silent', '--show-error', '--fail', '--proto', '=https',
                '--max-time', '30', '--max-filesize', '3000000', '--user-agent', AGENT,
                '--output', '-', '--write-out',
                '%{http_code}', url])
            check(raw[-3:] == b'200' and 3 < len(raw) <= 3000003, 'Réponse non exploitable')
            return raw[:-3]
    request = urllib.request.Request(url, headers={'User-Agent': AGENT})
    with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as r:
        data = r.read(3000001)
        check(r.status == 200 and 0 < len(data) <= 3000000, 'Réponse incomplète')
        return data


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.files = {}

    def handle_starttag(self, tag, attrs):
        if tag != 'a':
            return
        url = urllib.parse.urljoin(PAGE, dict(attrs).get('href') or '')
        if not re.fullmatch(re.escape(ROOT) + r'/contenu/telechargement/\d+/\d+/file/[-a-zA-Z0-9._+%()]+\.ods', url, re.I):
            return
        name = urllib.parse.unquote_plus(url.split('/')[-1]).upper()
        year = re.search(r'20\d\d', name)
        if year:
            for fund in ('DETR', 'DSIL'):
                if fund in name:
                    self.files[(int(year[0]), fund, url)] = True

    def latest(self):
        year = max(k[0] for k in self.files)
        files = [(f, u) for y, f, u in self.files if y == year]
        check(year >= 2026 and sorted(f for f, u in files) == ['DETR', 'DSIL']
              and len({u for f, u in files}) == 2, 'Programmation incomplète ou ambiguë')
        return year, sorted(files)


def analyze(data, fund, year):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        check(archive.getinfo('content.xml').file_size < 20000000, 'Tableau trop grand')
        xml = archive.read('content.xml')
    check(b'<!DOCTYPE' not in xml and b'<!ENTITY' not in xml, 'XML non pris en charge')
    rows = []
    for row in ET.fromstring(xml).iter(TABLE + 'table-row'):
        line = ' '.join(' '.join(''.join(p.itertext()) for p in row.iter(TEXT + 'p')).split())
        if line:
            rows.append(line)
    header = ' '.join(rows[:3]).upper()
    check(len(rows) >= 3 and fund in header and str(year) in header and 'SUBVENTION' in header,
          'Tableau non reconnu')
    matches = [line for line in rows if ORGUE.search(line)]
    check(len(matches) <= 50 and all(len(line) <= 2500 and not re.search(
        r'@|https?://|(?:\b0|\+33)[1-9](?:[ .-]?\d{2}){4}\b', line) for line in matches),
        'Vérification manuelle requise')
    return dict(sha256=hashlib.sha256(data).hexdigest(), n=len(rows), lignes=matches)


def main():
    rules = urllib.robotparser.RobotFileParser()
    try:
        rules.parse(get(ROOT + '/robots.txt').decode().splitlines())
    except urllib.error.HTTPError as error:
        if error.code not in (404, 410):
            raise
        rules.parse([])
    check(not rules.crawl_delay(AGENT) and not rules.request_rate(AGENT), 'Rythme à vérifier')
    time.sleep(40)
    parser = Links()
    parser.feed(get(PAGE, rules).decode())
    year, files = parser.latest()
    docs = []
    for fund, url in files:
        time.sleep(45)
        result = analyze(get(url, rules), fund, year)
        print(fund, year, result['n'], 'lignes dont', len(result['lignes']), 'avec mention d’orgue')
        docs.append(dict(fonds=fund, url=url, **result))
    summary = dict(source=PAGE, an=year, controle=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'), documents=docs)
    Path('controle.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
