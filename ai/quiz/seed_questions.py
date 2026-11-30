"""Build seed.json: hand-written, verified starter questions for the Soru Makinesi bank.

Every question goes through the same checks as model-made ones (quiz_app.validate): code must use only taught tools,
a coding question's solution must pass its tests, a multiple choice answer must match what the code really prints.
Run:  python3 seed_questions.py      (writes seed.json next to this file; the app loads it into the bank at start)
"""
import hashlib
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("QUIZ_DATA", os.path.join(HERE, "data_seedcheck"))
sys.path.insert(0, HERE)
import quiz_app  # noqa: E402

random.seed(7)
OUT: list = []


def qid(*parts) -> str:
    return "seed-" + hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:12]


def run_out(lang: str, code: str) -> str:
    r = quiz_app.run_snippet(lang, code)
    if r["code"] != 0:
        import re
        found = re.findall(r"\b(\w+Error)\b", r["err"])
        if not found:
            raise ValueError("no error name: " + r["err"][-200:])
        return found[-1]
    return r["out"].strip()


def mcq(lang, topics, title, code, wrong, explanation, question="Bu kod ne yazdirir?"):
    right = run_out(lang, code)
    opts = [right]
    for w in wrong + ["Hata verir", "None", "[]", "0"]:
        if len(opts) < 4 and all(quiz_app.norm(w) != quiz_app.norm(o) for o in opts):
            opts.append(w)
    random.shuffle(opts)
    OUT.append({"id": qid(lang, code), "qtype": "mcq", "lang": lang, "topics": topics, "title": title,
                "question": question, "code": code, "options": opts, "answer_index": opts.index(right),
                "explanation": explanation, "tries": 0})


def concept(topics, title, question, options, answer, explanation):
    opts = options[:]
    random.shuffle(opts)
    OUT.append({"id": qid("concept", question), "qtype": "mcq", "lang": "concept", "topics": topics, "title": title,
                "question": question, "code": "", "options": opts, "answer_index": opts.index(answer),
                "explanation": explanation, "tries": 0})


def coding(lang, qtype, topics, title, task, rules, fn, solution, template, signature, args_list, explanation):
    tests = [{"args": a, "expected": None} for a in args_list]
    res = quiz_app.run_tests(lang, solution, fn, tests)
    for t, r in zip(tests, res):
        if r["error"]:
            print("SKIP:", title, r["error"]); return
        t["expected"] = r["got"]
    OUT.append({"id": qid(lang, qtype, solution), "qtype": qtype, "lang": lang, "topics": topics, "title": title,
                "task": task, "rules": rules, "function_name": fn, "solution": solution, "template": template,
                "signature": signature, "tests": tests, "explanation": explanation, "tries": 0})


# ---------------------------------------------------------------- PYTHON multiple choice
DEVICES = [["tablet-1", "phone-1", "cam-2"], ["lobby", "door", "panel"], ["pos-1", "pos-2", "kiosk"]]
for i, (a, b, c) in enumerate(DEVICES):
    mcq("python", ["K01", "T17", "T16"], "Durum sayaci",
        f"logs = ['{a},OFFLINE', '{b},ONLINE', '{a},OFFLINE', '{c},OFFLINE']\ncounts = {{}}\nfor log in logs:\n"
        f"    name = log.split(',')[0].strip()\n    if log.split(',')[1] == 'OFFLINE':\n        counts[name] = counts.get(name, 0) + 1\nprint(counts)",
        [f"{{'{a}': 1, '{c}': 1}}", f"{{'{a}': 2, '{b}': 0, '{c}': 1}}", f"{{'{a}': 3}}"],
        "Sayac kalibi: d.get(name, 0) + 1. Sadece OFFLINE satirlar sayilir; ONLINE olan cihaz sozluge hic girmez.")

for i, line in enumerate(["  error: Disk FULL ", " WARN battery low", "INFO  boot ok  "]):
    mcq("python", ["T16", "T02", "T01"], "Temizle ve bol",
        f"line = '{line}'\nparts = line.strip().lower().split()\nprint(parts[0], len(parts))",
        [f"{line.split()[0]} {len(line.split())}", f"{line.strip().split()[0].lower()} {len(line.split()) + 1}",
         f"{line.strip().lower()} 1"],
        "strip bastaki ve sondaki bosluklari siler, lower kucuk harf yapar, split() bosluga gore boler. "
        "len(parts) parca sayisini verir, harf sayisini degil.")

for i, ms in enumerate([[120, 85, 450, 300], [9, 10, 100, 20], [1500, 250, 4000, 800]]):
    mcq("python", ["K09", "T08", "T07"], "Yavas istekler",
        f"ms = {ms}\nslow = [duration for duration in ms if duration > {sorted(ms)[1]}]\nprint(len(slow))",
        ["1", "2", "3", "4"],
        "Comprehension: 'ne ekliyorum / nereden / hangi sartla'. Sart saglanan elemanlar listeye girer, len kac tane oldugunu verir.")

for i, s in enumerate(["device-check", "nightly", "smoke-test"]):
    mcq("python", ["T06", "T08"], "Dilimleme",
        f"job = '{s}'\nprint(job[::-1][:3])",
        [s[:3], s[-3:], s[::-1][-3:], s[::-1][:3].upper()],
        "[::-1] yaziyi ters cevirir, [:3] ilk 3 harfi alir. Once ters cevirip sonra ilk 3'u alinca orijinalin son 3 harfi ters sirada gelir.")

mcq("python", ["T31"], "Tuple kilitli kutu",
    "record = ('tablet', 55)\nrecord[1] = 60\nprint(record)",
    ["('tablet', 60)", "('tablet', 55)", "['tablet', 60]"],
    "Tuple degistirilemez (immutable). record[1] = 60 TypeError verir. Degisecek veri icin liste kullan.")
mcq("python", ["T31", "T08"], "Tuple okuma",
    "rec = ('phone-1', 'OFFLINE', 12)\nname, state, battery = rec\nprint(state, battery + 1)",
    ["OFFLINE 13", "phone-1 13", "OFFLINE 121", "TypeError"],
    "Tuple okunabilir ve parcalanabilir (unpacking): name, state, battery = rec. Sadece degistirilemez.")

for i, (a, b) in enumerate([([1, 2], 3), (["smoke"], "nightly"), (["a", "b"], "c")]):
    mcq("python", ["T49", "T09", "T14"], "Ayni liste mi, kopya mi?",
        f"jobs = {a!r}\nbackup = jobs\nbackup.append({b!r})\nprint(len(jobs))",
        [str(len(a)), str(len(a) + 1), "0", str(len(a) + 2)],
        "backup = jobs kopya yapmaz, ayni listeye ikinci bir etiket yapistirir. backup'a eklenen jobs'ta da gorunur. Ayri liste icin jobs.copy().")
    mcq("python", ["T49", "T14"], "Kopya",
        f"jobs = {a!r}\nbackup = jobs.copy()\nbackup.append({b!r})\nprint(len(jobs), len(backup))",
        [f"{len(a)} {len(a) + 1}", f"{len(a) + 1} {len(a) + 1}", f"{len(a)} {len(a)}", f"{len(a) + 1} {len(a)}"],
        "jobs.copy() yeni bir liste yapar. backup'a eklenen jobs'u etkilemez.")

for i, xs in enumerate([[], ["online", "online"], ["online", "offline"]]):
    mcq("python", ["K06", "T08"], "Hepsi mi?",
        f"def all_online(states):\n    for state in states:\n        if state != 'online':\n            return False\n    return True\n\nprint(all_online({xs!r}))",
        ["True", "False", "None", "IndexError"],
        "Kalip A: kurali bozan ilk elemanda return False. Bos listede dongu hic donmez, return True calisir (kurali bozan yok).")

for i, (xs, t) in enumerate([(["55", "12", "8"], 20), (["90", "40"], 20), (["3", "4"], 5)]):
    mcq("python", ["K07", "T07", "T08"], "Ilk eslesme",
        f"def first_low(batteries):\n    for index in range(len(batteries)):\n        if int(batteries[index]) < {t}:\n            return index\n    return -1\n\nprint(first_low({xs!r}))",
        ["0", "1", "2", "-1"],
        "Kalip B: bulununca hemen return. Hicbiri yoksa dongu biter ve return -1 calisir. return -1 dongunun DISINDA.")

for i, xs in enumerate([[("cam", 40), ("tab", 80), ("pos", 80)], [("a", 0), ("b", 0)], [("x", 5), ("y", 9), ("z", 2)]]):
    mcq("python", ["K05", "T31"], "Rekor: deger ve sahibi",
        f"rows = {xs!r}\nbest = -1\nname = ''\nfor device, cpu in rows:\n    if cpu > best:\n        best = cpu\n        name = device\nprint(name, best)",
        [" ".join(map(str, max(xs, key=lambda r: r[1]))), f"{xs[-1][0]} {xs[-1][1]}", f"{xs[0][0]} {xs[0][1]}", "'' -1"],
        "Rekor -1'den baslar, > kullanildigi icin esitlikte ILK gelen kalir. Iki degisken: best karsilastirmak, name dondurmek icin.")

for i, names in enumerate([["tablet", "Cam", "phone"], ["b", "a", "C"], ["smoke", "Nightly", "api"]]):
    mcq("python", ["T20", "T02"], "Yazilarda min",
        f"names = {names!r}\nprint(min(names))",
        sorted(names, key=str.lower)[:1] + [n for n in names if n != min(names)][:2] + [min(names).lower()],
        "Yazilar harf koduna gore karsilastirilir: buyuk harfler kucuklerden ONCE gelir ('C' < 'a').")

for i, (xs, skip) in enumerate([([5, -1, 7, -3], 0), ([10, 20, 0, 30], 0), ([2, 4, 6], 4)]):
    mcq("python", ["T11", "T08"], "continue",
        f"total = 0\nfor value in {xs!r}:\n    if value <= {skip}:\n        continue\n    total += value\nprint(total)",
        [str(sum(xs)), str(sum(x for x in xs if x <= skip)), str(sum(x for x in xs if x > skip) + 1), "0"],
        "continue o turu atlar, dongu bir sonraki elemanla devam eder. return olsaydi fonksiyon biterdi.")

for i, (n, b) in enumerate([("tablet-1", 15), ("cam", 7), ("panel", 100)]):
    mcq("python", ["T18", "T07"], "f-string",
        f"name = '{n}'\nbattery = {b}\nprint(f'{{name}}: %{{battery + 5}}')",
        [f"{n}: %{b + 5}", f"{{name}}: %{{battery + 5}}", f"{n}: %{b}5", f"name: %{b + 5}"],
        "f-string icindeki {} ifadeyi calistirir: battery + 5 toplanir, sonra yaziya yerlesir.")

for i, (s, a, b) in enumerate([("ERROR-ERROR-INFO", "ERROR", "E"), ("a,b,,c", ",,", ","), ("cam 1 cam 2", "cam", "")]):
    mcq("python", ["T03", "T05"], "replace ve count",
        f"log = '{s}'\nprint(log.replace('{a}', '{b}').count('{b[:1] or ' '}'))",
        ["0", "1", "2", "3", "4"],
        "Python replace HEPSINI degistirir (TS'teki replace sadece ilkini). Sonra count kac tane oldugunu sayar.")

for i, xs in enumerate([["smoke", "api", "ui"], ["a"], ["tablet-1", "phone-1"]]):
    mcq("python", ["T04", "T41"], "join",
        f"jobs = {xs!r}\nprint(' | '.join(jobs) + '!' * 2)",
        [" | ".join(xs) + "!!", " | ".join(xs) + "!2", "|".join(xs) + "!!", str(xs) + "!!"],
        "join liste -> yazi yapar, aralarina ' | ' koyar. '!' * 2 yaziyi tekrar eder: '!!'.")

for i, (lines, p) in enumerate([(["ERROR db", "INFO ok", "ERROR api"], "ERROR"), (["/api/a", "/web/b", "/api/c"], "/api"),
                                (["test_login", "check_x", "test_sync"], "test_")]):
    mcq("python", ["T19", "K01", "T09"], "startswith",
        f"lines = {lines!r}\nhits = []\nfor line in lines:\n    if line.startswith('{p}'):\n        hits.append(line.split()[-1])\nprint(hits)",
        [str([x.split()[-1] for x in lines if not x.startswith(p)]), str(lines), "[]", str([x.split()[0] for x in lines if x.startswith(p)][:1])],
        "startswith sadece BASTAN bakar. Eslesen satirlarda istenen parca listeye eklenir.")

for i, ids in enumerate([["cam", "tab", "cam", "pos", "tab"], ["a", "a", "a"], ["x", "y"]]):
    mcq("python", ["K08", "T09"], "Sirali tekrarsiz",
        f"ids = {ids!r}\nseen = []\nfor device_id in ids:\n    if device_id not in seen:\n        seen.append(device_id)\nprint(seen)",
        [str(list(dict.fromkeys(ids))), str(ids), str(sorted(set(ids))), str(list(dict.fromkeys(ids))[::-1])],
        "not in ile kontrol, yoksa append: ilk gorulme sirasi korunur, tekrarlar atilir.")

for i, w in enumerate(["Level", "Kayak!", "abba "]):
    mcq("python", ["K10", "T02", "T16"], "Palindrom",
        f"word = '{w}'.strip().lower()\nprint(word == word[::-1])",
        ["True", "False", "None", "TypeError"],
        "Once normallestir (strip, lower), sonra tersiyle karsilastir. Isaretler silinmediyse sonucu bozar.")

mcq("python", ["T10", "T16", "T02"], "lambda",
    "clean = lambda text: text.strip().upper()\nprint(clean('  ok '))", ["OK", "'  OK '", "ok", "TypeError"],
    "lambda kucuk bir makine: text gelir, temizlenmis buyuk harfli hali cikar. TS: text => text.trim().toUpperCase()")
mcq("python", ["T10", "T07"], "lambda ile sayi",
    "to_sec = lambda ms: int(ms) / 1000\nprint(to_sec('1500'))", ["1.5", "1500", "1", "TypeError"],
    "int('1500') sayiya cevirir, / 1000 bolme sonucu ondalikli verir.")

for i, r in enumerate(["FAIL,PASS,FAIL,PASS,FAIL", "a,b,a", "x"]):
    mcq("python", ["T05", "T17"], "count",
        f"results = '{r}'\nprint(results.split(',').count('{r.split(',')[0]}'))", ["0", "1", "2", "3", "5"],
        "split(',') listeye cevirir, count listede kac kez gectigini sayar.")

for i, xs in enumerate([["a", "b", "c"], ["smoke", "api"], ["t1", "t2", "t3", "t4"]]):
    mcq("python", ["T13", "T14"], ".index ve .remove",
        f"xs = {xs!r}\nxs.remove('{xs[0]}')\nprint(xs.index('{xs[-1]}'))",
        [str(len(xs) - 2), str(len(xs) - 1), str(len(xs)), "ValueError"],
        "remove eleman siler (liste yerinde degisir), sonra index elemanin yeni sirasini verir.")

for i, (a, b) in enumerate([(2, 3), (3, 3), (1, 4)]):
    mcq("python", ["T15", "T08"], "Ic ice dongu",
        f"count = 0\nfor row in range({a}):\n    for column in range({b}):\n        count += 1\nprint(count)",
        [str(a * b), str(a + b), str(a * b + 1), str(b)],
        "Dis dongu her donusunde ic dongu bastan sona doner: toplam satir * sutun tur.")

for i, s in enumerate(["ERROR\tdisk\nINFO\tok", "a\tb", "x\ny\nz"]):
    mcq("python", ["T40", "T01"], "Kacis karakterleri",
        f"log = '{s.encode('unicode_escape').decode()}'\nprint(len(log.split()))", ["1", "2", "3", "4", "5"],
        "\\t (tab) ve \\n (yeni satir) birer bosluk karakteri. split() bunlarin hepsine gore boler.")

for i, s in enumerate(["device offline", "SMOKE test", "nightly"]):
    mcq("python", ["T39"], "title / capitalize",
        f"job = '{s}'\nprint(job.title(), job.capitalize())",
        [f"{s.title()} {s.capitalize()}", f"{s.capitalize()} {s.title()}", f"{s.upper()} {s}", f"{s} {s}"],
        "title her kelimenin ilk harfini buyutur; capitalize sadece ilk harfi buyutur, gerisini kucultur.")

# ---------------------------------------------------------------- TYPESCRIPT multiple choice
for i, xs in enumerate([[" A ", "b"], ["Tablet ", " PHONE"], ["x"]]):
    mcq("ts", ["S07", "S09"], "map",
        f"const ids: string[] = {json.dumps(xs)};\nconsole.log(ids.map(id => id.trim().toLowerCase()).join(','));",
        [",".join(x.strip().lower() for x in xs), ",".join(xs), ",".join(x.lower() for x in xs), "undefined"],
        "map her elemana ayni makineyi uygular ve yeni dizi verir: once trim, sonra toLowerCase.")

for i, xs in enumerate([["a", "b", "a"], ["cam", "cam", "cam"], ["x", "y"]]):
    mcq("ts", ["S03", "S02"], "Record sayac",
        f"const counts: Record<string, number> = {{}};\nfor (const state of {json.dumps(xs)}) {{\n  counts[state] = (counts[state] ?? 0) + 1;\n}}\nconsole.log(counts['{xs[0]}']);",
        ["1", "2", "3", "undefined", "NaN"],
        "?? 0 = yoksa 0 al (Python'daki d.get(k, 0)). Ilk gorulmede 0 + 1, sonra artar.")

for i, (xs, n) in enumerate([(["tablet-1,55", "phone-1,12"], 1), (["a,1", "b,2", "c,3"], 1), (["job,300"], 1)]):
    mcq("ts", ["S07", "S02"], "map + Number",
        f"const lines: string[] = {json.dumps(xs)};\nconst values = lines.map(line => Number(line.split(',')[{n}]));\nconsole.log(values.length, values[0] + 1);",
        [f"{len(xs)} {int(xs[0].split(',')[1]) + 1}", f"{len(xs)} {xs[0].split(',')[1]}1", f"1 {int(xs[0].split(',')[1]) + 1}",
         "undefined"],
        "Number sayiya cevirir; cevirmeseydin + yazi birlestirirdi ('55' + 1 = '551'). map eleman atmaz: uzunluk ayni.")

for i, (xs, k) in enumerate([(["smoke", "api"], "api"), (["tablet"], "phone"), (["a", "b"], "b")]):
    mcq("ts", ["S05"], "includes",
        f"const jobs: string[] = {json.dumps(xs)};\nconsole.log(jobs.includes('{k}'), '{k}' in {{ {k}: 1 }});",
        ["true true", "false true", "true false", "false false"],
        "includes dizide eleman arar. in sozlukte ANAHTAR arar. Python'da ikisi de 'in'.")

for i, s in enumerate(["ERROR db down", "info ok", "WARN  low"]):
    mcq("ts", ["S09", "S02"], "string metotlari",
        f"const line = '{s}';\nconsole.log(line.toUpperCase().startsWith('ERROR'), line.split(' ').length);",
        ["true 3", "false 3", "false 2", "true 2", "false 4", "true 4"],
        "startsWith bastan bakar (buyuk-kucuk harf onemli). split(' ') her tek boslukta boler, cift bosluk bos parca uretir.")

for i, (a, b) in enumerate([("55", 1), ("7", 3), ("10", 10)]):
    mcq("ts", ["S02", "S01"], "Yazi mi sayi mi?",
        f"const battery = '{a}';\nconsole.log(battery + {b}, Number(battery) + {b});",
        [f"{a}{b} {int(a) + b}", f"{int(a) + b} {int(a) + b}", f"{a}{b} {a}{b}", f"{int(a) + b} {a}{b}"],
        "Yazi + sayi = yazi birlestirme. Toplamak icin once Number ile sayiya cevir.")

mcq("ts", ["S01"], "const",
    "const limit = 20;\nlimit = 30;\nconsole.log(limit);", ["30", "20", "undefined", "TypeError"],
    "const ile tanimlanan degiskene yeni deger atanamaz (TypeError). Degisecekse let kullan.")
for i, (xs, sep) in enumerate([(["t1", "t2"], " - "), (["a"], ","), (["x", "y", "z"], "")]):
    mcq("ts", ["S09", "S07"], "join",
        f"const jobs: string[] = {json.dumps(xs)};\nconsole.log(jobs.map(job => job.toUpperCase()).join('{sep}'));",
        [sep.join(x.upper() for x in xs), sep.join(xs), ",".join(x.upper() for x in xs), "undefined"],
        "map ile buyuttuk, join ile aralarina ayrac koyup yaziya cevirdik.")
for i, (s, a, b) in enumerate([("a-b-c", "-", "+"), ("ERR ERR", "ERR", "OK"), ("x.y.z", ".", "/")]):
    mcq("ts", ["S09"], "replace (TS)",
        f"const text = '{s}';\nconsole.log(text.replace('{a}', '{b}'));",
        [s.replace(a, b, 1), s.replace(a, b), s, b],
        "TS'te replace SADECE ILKINI degistirir (hepsi icin replaceAll). Python'da replace hepsini degistirir.")
for i, xs in enumerate([[3, 9, 4], [10], [5, 5, 1]]):
    mcq("ts", ["S02", "S06"] if False else ["S02", "S01"], "for...of toplam",
        f"let total = 0;\nfor (const value of {json.dumps(xs)}) {{\n  total += value;\n}}\nconsole.log(total);",
        [str(sum(xs)), str(len(xs)), "0", "".join(map(str, xs))],
        "for...of elemanlari gezer (for...in sira numarasini verirdi).")
for i, xs in enumerate([["cam,a", "tab,b", "cam,c"], ["x,1"], ["p,1", "p,2", "p,3"]]):
    mcq("ts", ["S04", "S02"], "Gruplama",
        f"const groups: Record<string, string[]> = {{}};\nfor (const line of {json.dumps(xs)}) {{\n  const parts = line.split(',');\n"
        f"  if (!(parts[0] in groups)) {{\n    groups[parts[0]] = [];\n  }}\n  groups[parts[0]].push(parts[1]);\n}}\nconsole.log(groups['{xs[0].split(',')[0]}'].length);",
        ["1", "2", "3", "undefined"],
        "Gruplama: anahtar yoksa bos dizi ac (!(key in groups)), sonra push. Her anahtarin kendi listesi olur.")

# ---------------------------------------------------------------- CONCEPT questions (no code run)
concept(["B03"], "Smoke test", "Yeni bir build geldi. Uygulama aciliyor mu, giris yapiliyor mu diye 5 dakikalik hizli kontrol yapiyorsun. Bu hangi test turu?",
        ["Smoke test", "Regression test", "Performance test", "Exploratory test"], "Smoke test",
        "Smoke: build test edilmeye deger mi diye en temel akislari hizlica kontrol etmek.")
concept(["B03"], "Regression", "Bir hata duzeltildi. Duzeltmenin baska bir yeri bozmadigini gormek icin eski testlerin hepsini tekrar kosuyorsun. Bu hangisi?",
        ["Regression test", "Smoke test", "Sanity test", "Unit test"], "Regression test",
        "Regression: degisiklik sonrasi var olan ozelliklerin hala calistigini kontrol etmek.")
concept(["B03"], "Sanity", "Sadece duzeltilen login hatasina ve hemen etrafina dar bir kontrol yapiyorsun. Bu hangisi?",
        ["Sanity test", "Regression test", "Load test", "Smoke test"], "Sanity test",
        "Sanity: belirli bir degisikligin mantikli calistigini dar kapsamli kontrol etmek.")
concept(["P03"], "Locator", "Playwright'ta 'Giris' yazili butonu bulmanin onerilen yolu hangisi?",
        ["page.getByRole('button', { name: 'Giris' })", "page.locator('div > div > button:nth-child(3)')",
         "page.getByText('div')", "page.$('#btn123')"], "page.getByRole('button', { name: 'Giris' })",
        "getByRole kullanicinin gordugu gibi bulur ve sayfa yapisi degisince kirilmaz. Uzun CSS yollari kirilgandir.")
concept(["P03"], "Strict mode", "getByRole('button', { name: 'Kaydet' }) sayfada 2 butonla eslesiyor. Bu locator'a click() yapinca Playwright ne yapar?",
        ["Hata verir (strict mode)", "Ilkine tiklar", "Ikincisine tiklar", "Rastgele birine tiklar"], "Hata verir (strict mode)",
        "Strict mode: bir locator tek elemana isaret etmeli. Birden fazlaysa first(), nth() ya da daha net bir locator gerekir.")
concept(["P04"], "Assertion", "Bu satirin sorunu ne?  expect(page.getByText('Hos geldin'));",
        ["Matcher yok, test her zaman gecer", "await eksik oldugu icin hata verir", "getByText yanlis", "Sorun yok"],
        "Matcher yok, test her zaman gecer",
        "expect(...) tek basina bir sey kontrol etmez. toBeVisible() gibi bir matcher olmadan test hep gecer: sahte basari (false positive).")
concept(["P04"], "Guard assertion", "page.goto('/devices') sonrasi ilk is ne yapilmali?",
        ["Sayfaya ozgu bir elemanin gorundugunu dogrula", "Hemen tikla", "5 saniye bekle", "Sayfayi yenile"],
        "Sayfaya ozgu bir elemanin gorundugunu dogrula",
        "Guard assertion: dogru sayfada oldugunu kanitlar. Sabit bekleme (waitForTimeout) yerine kullanilir.")
concept(["P05"], "fill / press", "Arama kutusuna 'tablet' yazip Enter'a basmanin dogru yolu?",
        ["await box.fill('tablet'); await box.press('Enter');", "await box.type('tablet Enter');",
         "await box.click('tablet');", "await box.fill('tablet Enter');"], "await box.fill('tablet'); await box.press('Enter');",
        "fill metni yazar, press tusa basar. Tus adi 'Enter' yazi olarak yazilmaz.")
concept(["E01"], "Git", "Degisikliklerini GitHub'a gondermenin sirasi hangisi?",
        ["git add > git commit > git push", "git push > git add > git commit", "git commit > git add > git push", "git pull > git push"],
        "git add > git commit > git push",
        "add: neyi kaydedecegini sec. commit: kaydet (yerel). push: GitHub'a gonder.")
concept(["E01"], "git status", "git status 'Your branch is up to date' dedi. GitHub'da yeni commit kesinlikle yok mu?",
        ["Hayir, git status internete bakmaz; once git fetch gerekir", "Evet, kesinlikle yok", "git status her zaman GitHub'a sorar", "Sadece push sonrasi dogru"],
        "Hayir, git status internete bakmaz; once git fetch gerekir",
        "git status son bildigi duruma gore konusur. GitHub'in guncel halini ogrenmek icin git fetch.")
concept(["B01"], "Test tasarimi", "Bir arama kutusunu test ederken ILK yazacagin test hangisi olmali?",
        ["Gecerli bir kelimeyle normal arama (happy path)", "10.000 karakterlik metin", "Emoji ile arama", "SQL enjeksiyonu"],
        "Gecerli bir kelimeyle normal arama (happy path)",
        "Once ana akis (happy path) calisiyor mu, sonra sinir degerler, bos girdi ve kotu niyetli girdiler.")
concept(["B01"], "Sinir degeri", "Pil 20'nin ALTINDA ise uyari veriliyor. Sinir degeri testi icin en iyi degerler?",
        ["19, 20, 21", "0 ve 100", "50", "-1 ve 1000"], "19, 20, 21",
        "Hatalar en cok sinirda cikar: sinirin bir alti, kendisi ve bir ustu.")
concept(["P13"], "first / nth", "Listede 5 cihaz satiri var. Ucuncusunu almak icin?",
        ["rows.nth(2)", "rows.nth(3)", "rows.first(3)", "rows[3]"], "rows.nth(2)",
        "nth sifirdan baslar: 0 birinci, 2 ucuncu.")
concept(["P11"], "CI", "Her pull request'te Playwright testlerinin otomatik kosmasi neyi saglar?",
        ["Hatali kod birlesmeden yakalanir", "Testler daha hizli yazilir", "Sunucu maliyeti duser", "Manuel test tamamen biter"],
        "Hatali kod birlesmeden yakalanir",
        "CI kalite kapisidir: kirmiziysa merge yok. Hata erken ve ucuz yakalanir.")
concept(["P02"], "async/await", "Playwright testinde await unutulursa ne olur?",
        ["Satir bitmeden sonraki satir calisir, test kararsizlasir", "Hicbir sey olmaz", "Test daha hizli ve guvenli olur", "Derleme hatasi verir"],
        "Satir bitmeden sonraki satir calisir, test kararsizlasir",
        "Playwright islemleri Promise doner. await beklemezse sira bozulur: flaky test.")

# ---------------------------------------------------------------- PYTHON coding (fill + scratch)
PY = [
    ("count_errors", ["K01", "T19", "T16"], "Hata satiri say", "Kac satirin ERROR ile basladigini SAYI olarak dondur.",
     ["Ara: strip sonrasi 'ERROR' ile baslayan satir   ['ERROR x', 'INFO y'] -> 1", "Dondur: bos liste -> 0"],
     "def count_errors(lines):\n    count = 0\n    for line in lines:\n        if line.strip().startswith('ERROR'):\n            count += 1\n    return count",
     "def count_errors(lines):\n    count = 0\n    for line in lines:\n        if line.___().startswith('ERROR'):\n            count += ___\n    return count",
     [[["ERROR db", "INFO ok", "ERROR api"]], [[]], [["  ERROR x"]], [["INFO no ERROR"]]],
     "Sayac kalibi: 0'dan basla, sart saglaninca 1 ekle, sonda dondur. startswith sadece bastan bakar."),
    ("offline_ids", ["K09", "T17", "T16"], "Offline cihazlar", "Durumu offline olan cihazlarin ID'lerini liste olarak dondur. Satir: 'id,durum'",
     ["Temizle: bosluklari sil   [' cam , offline '] -> ['cam']", "Dondur: sira korunur, bos -> []"],
     "def offline_ids(lines):\n    return [line.split(',')[0].strip() for line in lines if line.split(',')[1].strip() == 'offline']",
     "def offline_ids(lines):\n    return [line.split(',')[___].strip() for line in lines if line.split(',')[1].strip() == '___']",
     [[["tab,online", "cam,offline", "pos,offline"]], [[" cam , offline "]], [[]], [["a,online"]]],
     "Comprehension: ne ekliyorum (ID), nereden (lines), hangi sartla (durum offline)."),
    ("slowest_name", ["K05", "T17", "T07"], "En yavas test", "En yavas testin ADINI dondur. Satir: 'test,ms'",
     ["Ara: ms en buyuk olan; esitlikte ilk gelen   ['a,5', 'b,5'] -> 'a'", "Dondur: bos -> ''"],
     "def slowest_name(lines):\n    best = -1\n    name = ''\n    for line in lines:\n        parts = line.split(',')\n        if int(parts[1]) > best:\n            best = int(parts[1])\n            name = parts[0]\n    return name",
     "def slowest_name(lines):\n    best = ___\n    name = ''\n    for line in lines:\n        parts = line.split(',')\n        if int(parts[1]) ___ best:\n            best = int(parts[1])\n            name = parts[0]\n    return name",
     [[["login,120", "sync,900", "boot,300"]], [["a,5", "b,5"]], [[]], [["x,0"]]],
     "Rekor iki degiskenle: best karsilastirmak icin, name dondurmek icin. -1'den basla, > ile esitlikte ilk kalir."),
    ("group_by_device", ["K02", "T17", "T09"], "Cihaza gore grupla", "Her cihazin hatalarini liste olarak tutan sozluk dondur. Satir: 'cihaz,hata'",
     ["Grupla: ayni cihazin hatalari ayni listede   ['cam,e1', 'cam,e2'] -> {'cam': ['e1', 'e2']}", "Dondur: bos -> {}"],
     "def group_by_device(lines):\n    groups = {}\n    for line in lines:\n        dev, err = line.split(',')\n        if dev not in groups:\n            groups[dev] = []\n        groups[dev].append(err)\n    return groups",
     "def group_by_device(lines):\n    groups = {}\n    for line in lines:\n        dev, err = line.split(',')\n        if dev ___ groups:\n            groups[dev] = []\n        groups[dev].___(err)\n    return groups",
     [[["cam,e1", "tab,e2", "cam,e3"]], [[]], [["a,x"]]],
     "Gruplama: anahtar yoksa bos liste ac (if not in), sonra append. Liste her satirda sifirlanmaz."),
    ("total_ms", ["K03", "T17", "T07"], "Job basina toplam sure", "Her job'in toplam milisaniyesini tutan sozluk dondur. Satir: 'job,ms'",
     ["Topla: ayni job'in sureleri toplanir   ['a,5', 'a,7'] -> {'a': 12}", "Dondur: bos -> {}"],
     "def total_ms(lines):\n    totals = {}\n    for line in lines:\n        job, ms = line.split(',')\n        totals[job] = totals.get(job, 0) + int(ms)\n    return totals",
     "def total_ms(lines):\n    totals = {}\n    for line in lines:\n        job, ms = line.split(',')\n        totals[job] = totals.get(job, ___) + ___(ms)\n    return totals",
     [[["smoke,120", "nightly,300", "smoke,80"]], [[]], [["x,0"]]],
     "Toplama kalibi: d.get(k, 0) + tutar. int'e cevirmeyi unutursan yazilar birlesir."),
    ("first_low", ["K07", "T07", "T08"], "Ilk dusuk pil", "Pili 20'nin altindaki ILK satirin sirasini dondur. Satir: 'cihaz,pil'",
     ["Ara: pil < 20 (tam 20 sayilmaz)   ['a,20', 'b,5'] -> 1", "Dondur: yoksa -1"],
     "def first_low(lines):\n    for index in range(len(lines)):\n        if int(lines[index].split(',')[1]) < 20:\n            return index\n    return -1",
     "def first_low(lines):\n    for index in range(len(lines)):\n        if int(lines[index].split(',')[1]) < 20:\n            return ___\n    return ___",
     [[["a,55", "b,12", "c,8"]], [["a,20", "b,5"]], [["a,90"]], [[]]],
     "Kalip B: bulununca hemen return; return -1 dongunun DISINDA (butun cekmecelere bakmadan 'yok' denmez)."),
    ("all_passed", ["K06", "T16", "T02"], "Hepsi gecti mi", "Butun sonuclar PASS ise True, degilse False dondur.",
     ["Temizle: bosluk ve harf farki onemsiz   [' pass '] -> True", "Dondur: bos liste -> True"],
     "def all_passed(results):\n    for result in results:\n        if result.strip().upper() != 'PASS':\n            return False\n    return True",
     "def all_passed(results):\n    for result in results:\n        if result.strip().upper() != 'PASS':\n            return ___\n    return ___",
     [[["PASS", "pass"]], [["PASS", "FAIL"]], [[]], [[" pass "]]],
     "Kalip A: kurali bozan ilk elemanda False; dongu bitti ise True. Bos listede True."),
    ("unique_ids", ["K08", "T09", "T16"], "Tekrarsiz ID'ler", "ID'leri tekrarsiz ve ilk gorulme sirasiyla liste olarak dondur.",
     ["Temizle: bosluklari sil   [' a', 'a'] -> ['a']", "Dondur: bos -> []"],
     "def unique_ids(ids):\n    seen = []\n    for device_id in ids:\n        device_id = device_id.strip()\n        if device_id not in seen:\n            seen.append(device_id)\n    return seen",
     "def unique_ids(ids):\n    seen = []\n    for device_id in ids:\n        device_id = device_id.strip()\n        if device_id ___ seen:\n            seen.___(device_id)\n    return seen",
     [[["cam", "tab", "cam"]], [[" a", "a "]], [[]]],
     "not in + append: sira korunur. (set sirayi bozar ve henuz ogrenmedik.)"),
    ("clean_name", ["T16", "T03", "T39"], "Cihaz adini temizle", "Cihaz adini temizleyip donustur: bosluklari sil, '_' yerine bosluk koy, kelimelerin ilk harfini buyut.",
     ["Ornek   '  lobby_screen ' -> 'Lobby Screen'", "Dondur: bos yazi -> ''"],
     "def clean_name(name):\n    return name.strip().replace('_', ' ').title()",
     "def clean_name(name):\n    return name.___().replace('_', ' ').___()",
     [["  lobby_screen "], [""], ["door_cam_2"]],
     "Zincir: strip > replace > title. Her metot YENI yazi dondurur."),
    ("error_codes", ["K09", "T19", "T17"], "5xx kodlari", "Sunucu hatasi (5 ile baslayan) kodlarini liste olarak dondur. Satir: 'adres,kod'",
     ["Ara: kod '5' ile baslar   ['/a,503'] -> ['503']", "Dondur: bos -> []"],
     "def error_codes(lines):\n    return [line.split(',')[1] for line in lines if line.split(',')[1].startswith('5')]",
     "def error_codes(lines):\n    return [line.split(',')[1] for line in lines if line.split(',')[1].___('5')]",
     [[["/a,200", "/b,503", "/c,500"]], [[]], [["/x,404"]]],
     "Comprehension + startswith. Kod yazi olarak kalir; sayiya cevirmeye gerek yok."),
    ("avg_battery", ["T20", "T17", "T07"], "Ortalama pil", "Pil degerlerinin ortalamasini dondur. Satir: 'cihaz,pil'",
     ["Hesapla: toplam / adet   ['a,50', 'b,70'] -> 60.0", "Dondur: bos -> 0"],
     "def avg_battery(lines):\n    if len(lines) == 0:\n        return 0\n    vals = [int(line.split(',')[1]) for line in lines]\n    return sum(vals) / len(vals)",
     "def avg_battery(lines):\n    if len(lines) == 0:\n        return ___\n    vals = [int(line.split(',')[1]) for line in lines]\n    return ___(vals) / len(vals)",
     [[["a,50", "b,70"]], [[]], [["x,33"]]],
     "sum(liste) / len(liste). Bos listede sifira bolme olmasin diye once kontrol."),
    ("fail_report", ["T18", "K01", "T19"], "Basarisiz rapor satiri", "Kac testin FAIL oldugunu 'FAIL: n' yazisi olarak dondur.",
     ["Ara: 'FAIL' ile baslayan satir   ['FAIL a', 'PASS b'] -> 'FAIL: 1'", "Dondur: bos -> 'FAIL: 0'"],
     "def fail_report(lines):\n    count = 0\n    for line in lines:\n        if line.startswith('FAIL'):\n            count += 1\n    return f'FAIL: {count}'",
     "def fail_report(lines):\n    count = 0\n    for line in lines:\n        if line.startswith('FAIL'):\n            count += 1\n    return f'FAIL: {___}'",
     [[["FAIL a", "PASS b", "FAIL c"]], [[]], [["PASS x", "FAILED y"]]],
     "Sayac + f-string. f'...{count}...' degiskeni yazinin icine yerlestirir."),
]
for k, (fn, topics, title, task, rules, sol, tmpl, args, expl) in enumerate(PY):
    sig = sol.splitlines()[0]
    coding("python", "fill" if k % 2 == 0 else "scratch", topics, title, task, rules, fn, sol, tmpl, sig, args, expl)
    coding("python", "scratch" if k % 2 == 0 else "fill", topics, title + " (2)", task, rules, fn, sol, tmpl, sig,
           list(reversed(args)), expl)

# ---------------------------------------------------------------- TYPESCRIPT coding (fill + scratch)
TS = [
    ("cleanIds", ["S07", "S09"], "ID temizle", "Cihaz ID'lerini temizleyip buyuk harfli yeni dizi dondur. map ile yaz.",
     ["Donustur: trim + toUpperCase   [' tab '] -> ['TAB']", "Dondur: bos -> []"],
     "function cleanIds(ids: string[]): string[] {\n  return ids.map(device_id => device_id.trim().toUpperCase());\n}",
     "function cleanIds(ids: string[]): string[] {\n  return ids.___(device_id => device_id.trim().___());\n}",
     [[[" tab ", "cam"]], [[]], [["a"]]], "map her elemana ayni islemi uygular ve yeni dizi verir."),
    ("jobNames", ["S07", "S02", "S09"], "Job adlari", "Build satirlarindan job adlarini dizi olarak dondur. Satir: 'job,saniye'",
     ["Donustur: ilk parca, bosluksuz   [' nightly ,300'] -> ['nightly']", "Dondur: bos -> []"],
     "function jobNames(lines: string[]): string[] {\n  return lines.map(line => line.split(',')[0].trim());\n}",
     "function jobNames(lines: string[]): string[] {\n  return lines.map(line => line.split(',')[___].___());\n}",
     [[["smoke,15", " nightly ,300"]], [[]], [["a,1"]]], "split ile parcala, [0] ilk parca, trim bosluklari siler."),
    ("countStates", ["S03", "S02"], "Durum sayaci", "Her durumun kac kez gectigini sayan Record dondur.",
     ["Say: ['ON','OFF','ON'] -> {ON: 2, OFF: 1}", "Dondur: bos -> {}"],
     "function countStates(states: string[]): Record<string, number> {\n  const counts: Record<string, number> = {};\n  for (const state of states) {\n    counts[state] = (counts[state] ?? 0) + 1;\n  }\n  return counts;\n}",
     "function countStates(states: string[]): Record<string, number> {\n  const counts: Record<string, number> = {};\n  for (const state ___ states) {\n    counts[state] = (counts[state] ?? ___) + 1;\n  }\n  return counts;\n}",
     [[["ON", "OFF", "ON"]], [[]], [["X"]]], "?? 0 = yoksa 0 al. for...of elemanlari gezer."),
    ("secs", ["S07", "S02"], "Milisaniyeden saniyeye", "Test surelerini saniye olarak sayi dizisi dondur. Satir: 'test,ms'",
     ["Donustur: Number(ms) / 1000   ['t,1500'] -> [1.5]", "Dondur: bos -> []"],
     "function secs(lines: string[]): number[] {\n  return lines.map(line => Number(line.split(',')[1]) / 1000);\n}",
     "function secs(lines: string[]): number[] {\n  return lines.map(line => ___(line.split(',')[1]) / 1000);\n}",
     [[["login,1500", "sync,250"]], [[]], [["x,0"]]], "Number olmadan '1500' / 1000 da calisir ama yazi + sayi tuzagina dusmemek icin cevir."),
    ("groupErrors", ["S04", "S02"], "Hatalari grupla", "Her cihazin hatalarini dizi olarak tutan Record dondur. Satir: 'cihaz,hata'",
     ["Grupla: ['cam,e1','cam,e2'] -> {cam: ['e1','e2']}", "Dondur: bos -> {}"],
     "function groupErrors(lines: string[]): Record<string, string[]> {\n  const groups: Record<string, string[]> = {};\n  for (const line of lines) {\n    const parts = line.split(',');\n    if (!(parts[0] in groups)) {\n      groups[parts[0]] = [];\n    }\n    groups[parts[0]].push(parts[1]);\n  }\n  return groups;\n}",
     "function groupErrors(lines: string[]): Record<string, string[]> {\n  const groups: Record<string, string[]> = {};\n  for (const line of lines) {\n    const parts = line.split(',');\n    if (!(parts[0] ___ groups)) {\n      groups[parts[0]] = [];\n    }\n    groups[parts[0]].___(parts[1]);\n  }\n  return groups;\n}",
     [[["cam,e1", "tab,e2", "cam,e3"]], [[]], [["a,x"]]], "Gruplama: !(key in groups) ise bos dizi ac, sonra push."),
    ("hasDevice", ["S05", "S09"], "Cihaz listede mi", "Aranan cihaz listede varsa true dondur. Buyuk-kucuk harf ayni sayilir.",
     ["Ara: ['Tab','cam'], 'TAB' -> true", "Dondur: bos liste -> false"],
     "function hasDevice(ids: string[], target: string): boolean {\n  return ids.map(device_id => device_id.toLowerCase()).includes(target.toLowerCase());\n}",
     "function hasDevice(ids: string[], target: string): boolean {\n  return ids.map(device_id => device_id.toLowerCase()).___(target.toLowerCase());\n}",
     [[["Tab", "cam"], "TAB"], [[], "x"], [["a"], "b"]], "Once hepsini kucuk harfe cevir (map), sonra includes ile ara."),
]
for k, (fn, topics, title, task, rules, sol, tmpl, args, expl) in enumerate(TS):
    sig = sol.splitlines()[0]
    coding("ts", "fill" if k % 2 == 0 else "scratch", topics, title, task, rules, fn, sol, tmpl, sig, args, expl)
    coding("ts", "scratch" if k % 2 == 0 else "fill", topics, title + " (2)", task, rules, fn, sol, tmpl, sig,
           list(reversed(args)), expl)

# ---------------------------------------------------------------- PREVIEW: writing tests (Python) and SQL
# Written in English with the Turkish text alongside (q["tr"]). Shown only when picked on purpose
# ("Write tests" type, "SQL" language): these topics are not taught yet.
def testwrite(title, task, rules, fn, solution, mutants, args_list, explanation, tr, lang="python", topics=("C00", "K01")):
    tests = [{"args": a, "expected": None} for a in args_list]
    for t, r in zip(tests, quiz_app.run_tests(lang, solution, fn, tests)):
        t["expected"] = r["got"]
    OUT.append({"id": qid("testwrite", solution), "qtype": "testwrite", "lang": lang, "topics": list(topics),
                "title": title, "task": task, "rules": rules, "function_name": fn, "solution": solution,
                "mutants": mutants, "tests": tests, "explanation": explanation, "tr": tr, "tries": 0})


def sqlq(title, task, rules, schema, solution, explanation, tr):
    OUT.append({"id": qid("sql", solution), "qtype": "query", "lang": "sql", "topics": ["D00"], "title": title,
                "task": task, "rules": rules, "schema": schema, "solution": solution, "explanation": explanation,
                "tr": tr, "tries": 0})


testwrite("Test the error counter", "count_errors(lines) returns how many lines start with ERROR (after strip).",
          ["['ERROR db', 'INFO ok'] -> 1", "[] -> 0", "['  ERROR x'] -> 1 (spaces at the start do not matter)"],
          "count_errors",
          "def count_errors(lines):\n    count = 0\n    for line in lines:\n        if line.strip().startswith('ERROR'):\n            count += 1\n    return count",
          ["def count_errors(lines):\n    count = 0\n    for line in lines:\n        if line.startswith('ERROR'):\n            count += 1\n    return count",
           "def count_errors(lines):\n    count = 0\n    for line in lines:\n        if 'ERROR' in line:\n            count += 1\n    return count",
           "def count_errors(lines):\n    count = 1\n    for line in lines:\n        if line.strip().startswith('ERROR'):\n            count += 1\n    return count"],
          [[["ERROR db", "INFO ok"]], [[]], [["  ERROR x"]], [["INFO no ERROR"]]],
          "Bug 1 forgets strip (misses '  ERROR x'). Bug 2 uses 'in' (counts 'INFO no ERROR'). Bug 3 starts the counter at 1 (empty list gives 1).",
          {"title": "Hata sayacini test et", "task": "count_errors(lines) ERROR ile baslayan satir sayisini dondurur (strip sonrasi).",
           "rules": ["['ERROR db', 'INFO ok'] -> 1", "[] -> 0", "['  ERROR x'] -> 1 (bastaki bosluk onemsiz)"],
           "explanation": "1. hata strip'i unutur. 2. hata 'in' kullanir ('INFO no ERROR' sayilir). 3. hata sayaci 1'den baslatir (bos liste 1 verir)."})
testwrite("Test the low-battery finder", "first_low(lines) returns the index of the FIRST line 'device,battery' with battery below 20, or -1.",
          ["['a,55', 'b,12'] -> 1", "['a,20'] -> -1 (exactly 20 is not low)", "[] -> -1"], "first_low",
          "def first_low(lines):\n    for index in range(len(lines)):\n        if int(lines[index].split(',')[1]) < 20:\n            return index\n    return -1",
          ["def first_low(lines):\n    for index in range(len(lines)):\n        if int(lines[index].split(',')[1]) <= 20:\n            return index\n    return -1",
           "def first_low(lines):\n    found = -1\n    for index in range(len(lines)):\n        if int(lines[index].split(',')[1]) < 20:\n            found = index\n    return found",
           "def first_low(lines):\n    for index in range(len(lines)):\n        if int(lines[index].split(',')[1]) < 20:\n            return index\n        return -1\n    return -1"],
          [[["a,55", "b,12"]], [["a,20"]], [[]], [["a,5", "b,3"]], [["a,50", "b,40", "c,1"]]],
          "Bug 1 uses <= (20 counts as low). Bug 2 returns the LAST low line. Bug 3 has return -1 inside the loop (only looks at the first line).",
          {"title": "Dusuk pil bulucuyu test et", "task": "first_low(lines) pili 20'nin altindaki ILK 'cihaz,pil' satirinin sirasini dondurur, yoksa -1.",
           "rules": ["['a,55', 'b,12'] -> 1", "['a,20'] -> -1 (tam 20 dusuk degil)", "[] -> -1"],
           "explanation": "1. hata <= kullanir (20 dusuk sayilir). 2. hata SON dusuk satiri dondurur. 3. hatada return -1 dongunun icinde (sadece ilk satira bakar)."})
testwrite("Test the unique IDs", "unique_ids(ids) returns IDs without duplicates, first-seen order, spaces removed.",
          ["['cam', 'tab', 'cam'] -> ['cam', 'tab']", "[' a', 'a '] -> ['a']", "[] -> []"], "unique_ids",
          "def unique_ids(ids):\n    seen = []\n    for device_id in ids:\n        device_id = device_id.strip()\n        if device_id not in seen:\n            seen.append(device_id)\n    return seen",
          ["def unique_ids(ids):\n    seen = []\n    for device_id in ids:\n        if device_id not in seen:\n            seen.append(device_id)\n    return seen",
           "def unique_ids(ids):\n    seen = []\n    for device_id in ids:\n        device_id = device_id.strip()\n        seen.append(device_id)\n    return seen",
           "def unique_ids(ids):\n    seen = []\n    for device_id in ids:\n        device_id = device_id.strip()\n        if device_id not in seen:\n            seen.append(device_id)\n    return seen[::-1]"],
          [[["cam", "tab", "cam"]], [[" a", "a "]], [[]], [["x", "y"]]],
          "Bug 1 forgets strip. Bug 2 keeps duplicates. Bug 3 returns the list reversed (order is wrong).",
          {"title": "Tekrarsiz ID'leri test et", "task": "unique_ids(ids) ID'leri tekrarsiz, ilk gorulme sirasiyla, bosluksuz dondurur.",
           "rules": ["['cam', 'tab', 'cam'] -> ['cam', 'tab']", "[' a', 'a '] -> ['a']", "[] -> []"],
           "explanation": "1. hata strip'i unutur. 2. hata tekrarlari birakir. 3. hata listeyi ters dondurur (sira yanlis)."})
testwrite("Test all-passed", "all_passed(results) returns True if every result is PASS (spaces and case do not matter). Empty list: True.",
          ["['PASS', 'pass'] -> True", "['PASS', 'FAIL'] -> False", "[] -> True"], "all_passed",
          "def all_passed(results):\n    for result in results:\n        if result.strip().upper() != 'PASS':\n            return False\n    return True",
          ["def all_passed(results):\n    for result in results:\n        if result != 'PASS':\n            return False\n    return True",
           "def all_passed(results):\n    if len(results) == 0:\n        return False\n    for result in results:\n        if result.strip().upper() != 'PASS':\n            return False\n    return True",
           "def all_passed(results):\n    for result in results:\n        if result.strip().upper() == 'PASS':\n            return True\n    return False"],
          [[["PASS", "pass"]], [["PASS", "FAIL"]], [[]], [[" pass "]], [["FAIL", "PASS"]]],
          "Bug 1 does not clean case/spaces. Bug 2 says False for an empty list. Bug 3 returns True at the first PASS (pattern A turned upside down).",
          {"title": "Hepsi gecti mi'yi test et", "task": "all_passed(results) her sonuc PASS ise True dondurur (bosluk/harf onemsiz). Bos liste: True.",
           "rules": ["['PASS', 'pass'] -> True", "['PASS', 'FAIL'] -> False", "[] -> True"],
           "explanation": "1. hata harf/bosluk temizlemez. 2. hata bos listeye False der. 3. hata ilk PASS'te True dondurur (kalip A ters cevrilmis)."})
testwrite("Test the total time per job", "total_ms(lines) returns a dict with each job's total milliseconds. Line: 'job,ms'.",
          ["['a,5', 'a,7'] -> {'a': 12}", "[] -> {}"], "total_ms",
          "def total_ms(lines):\n    totals = {}\n    for line in lines:\n        job, ms = line.split(',')\n        totals[job] = totals.get(job, 0) + int(ms)\n    return totals",
          ["def total_ms(lines):\n    totals = {}\n    for line in lines:\n        job, ms = line.split(',')\n        totals[job] = int(ms)\n    return totals",
           "def total_ms(lines):\n    totals = {}\n    for line in lines:\n        job, ms = line.split(',')\n        totals[job] = totals.get(job, 0) + 1\n    return totals",
           "def total_ms(lines):\n    totals = {}\n    for line in lines:\n        job, ms = line.split(',')\n        totals[job] = totals.get(job, 1) + int(ms)\n    return totals"],
          [[["a,5", "a,7"]], [[]], [["smoke,120", "nightly,300", "smoke,80"]]],
          "Bug 1 keeps only the last time (no sum). Bug 2 counts lines instead of adding ms. Bug 3 starts each job at 1.",
          {"title": "Job basina toplam sureyi test et", "task": "total_ms(lines) her job'in toplam milisaniyesini sozluk olarak dondurur. Satir: 'job,ms'.",
           "rules": ["['a,5', 'a,7'] -> {'a': 12}", "[] -> {}"],
           "explanation": "1. hata sadece son sureyi tutar (toplamaz). 2. hata ms yerine satir sayar. 3. hata her job'i 1'den baslatir."})
testwrite("Test the palindrome check", "is_palindrome(word) returns True if the word reads the same backwards after strip and lower.",
          ["'Level' -> True", "'abc' -> False", "' abba' -> True"], "is_palindrome",
          "def is_palindrome(word):\n    clean = word.strip().lower()\n    return clean == clean[::-1]",
          ["def is_palindrome(word):\n    return word == word[::-1]",
           "def is_palindrome(word):\n    clean = word.lower()\n    return clean == clean[::-1]",
           "def is_palindrome(word):\n    clean = word.strip().lower()\n    return clean[0] == clean[-1]"],
          [["Level"], ["abc"], [" abba"], ["abca"], ["Noon"]],
          "Bug 1 does not normalize (Level fails). Bug 2 forgets strip. Bug 3 compares only the first and last letter ('abca' looks like a palindrome).",
          {"title": "Palindrom kontrolunu test et", "task": "is_palindrome(word) strip ve lower sonrasi kelime tersiyle ayniysa True dondurur.",
           "rules": ["'Level' -> True", "'abc' -> False", "' abba' -> True"],
           "explanation": "1. hata normallestirmez (Level kalir). 2. hata strip'i unutur. 3. hata sadece ilk ve son harfe bakar ('abca' palindrom gibi gorunur)."})

testwrite("Test cleanIds", "cleanIds(ids) returns a new array: every ID trimmed and in upper case.",
          ["[' tab ', 'cam'] -> ['TAB', 'CAM']", "[] -> []"], "cleanIds",
          "function cleanIds(ids: string[]): string[] {\n  return ids.map(id => id.trim().toUpperCase());\n}",
          ["function cleanIds(ids: string[]): string[] {\n  return ids.map(id => id.toUpperCase());\n}",
           "function cleanIds(ids: string[]): string[] {\n  return ids.map(id => id.trim().toLowerCase());\n}",
           "function cleanIds(ids: string[]): string[] {\n  return ids.map(id => id.trim());\n}"],
          [[[" tab ", "cam"]], [[]], [["a"]]],
          "Bug 1 forgets trim. Bug 2 uses toLowerCase. Bug 3 forgets toUpperCase.",
          {"title": "cleanIds'i test et", "task": "cleanIds(ids) yeni bir dizi dondurur: her ID trim edilmis ve buyuk harf.",
           "rules": ["[' tab ', 'cam'] -> ['TAB', 'CAM']", "[] -> []"],
           "explanation": "1. hata trim'i unutur. 2. hata toLowerCase kullanir. 3. hata toUpperCase'i unutur."},
          lang="ts", topics=("C00", "S07"))
testwrite("Test countStates", "countStates(states) returns a Record with how many times each status appears.",
          ["['ON', 'OFF', 'ON'] -> {ON: 2, OFF: 1}", "[] -> {}"], "countStates",
          "function countStates(states: string[]): Record<string, number> {\n  const counts: Record<string, number> = {};\n  for (const state of states) {\n    counts[state] = (counts[state] ?? 0) + 1;\n  }\n  return counts;\n}",
          ["function countStates(states: string[]): Record<string, number> {\n  const counts: Record<string, number> = {};\n  for (const state of states) {\n    counts[state] = (counts[state] ?? 1) + 1;\n  }\n  return counts;\n}",
           "function countStates(states: string[]): Record<string, number> {\n  const counts: Record<string, number> = {};\n  for (const state of states) {\n    counts[state] = 1;\n  }\n  return counts;\n}",
           "function countStates(states: string[]): Record<string, number> {\n  const counts: Record<string, number> = {};\n  for (const state in states) {\n    counts[state] = (counts[state] ?? 0) + 1;\n  }\n  return counts;\n}"],
          [[["ON", "OFF", "ON"]], [[]], [["X"]]],
          "Bug 1 starts at 1 (?? 1). Bug 2 never adds (always 1). Bug 3 uses for...in, so it counts indexes 0, 1, 2 instead of values.",
          {"title": "countStates'i test et", "task": "countStates(states) her durumun kac kez gectigini sayan Record dondurur.",
           "rules": ["['ON', 'OFF', 'ON'] -> {ON: 2, OFF: 1}", "[] -> {}"],
           "explanation": "1. hata 1'den baslar (?? 1). 2. hata hic toplamaz (hep 1). 3. hata for...in kullanir, degerleri degil 0, 1, 2 sira numaralarini sayar."},
          lang="ts", topics=("C00", "S03"))
testwrite("Test hasDevice", "hasDevice(ids, target) returns true if target is in ids. Upper and lower case count as the same.",
          ["(['Tab', 'cam'], 'TAB') -> true", "([], 'x') -> false", "(['a'], 'b') -> false"], "hasDevice",
          "function hasDevice(ids: string[], target: string): boolean {\n  return ids.map(id => id.toLowerCase()).includes(target.toLowerCase());\n}",
          ["function hasDevice(ids: string[], target: string): boolean {\n  return ids.map(id => id.toLowerCase()).includes(target);\n}",
           "function hasDevice(ids: string[], target: string): boolean {\n  return ids.includes(target);\n}",
           "function hasDevice(ids: string[], target: string): boolean {\n  return ids.length > 0;\n}"],
          [[["Tab", "cam"], "TAB"], [[], "x"], [["a"], "b"], [["cam"], "cam"]],
          "Bug 1 does not lower the target. Bug 2 ignores case. Bug 3 says true for any non-empty list.",
          {"title": "hasDevice'i test et", "task": "hasDevice(ids, target) target listede varsa true dondurur. Buyuk-kucuk harf ayni sayilir.",
           "rules": ["(['Tab', 'cam'], 'TAB') -> true", "([], 'x') -> false", "(['a'], 'b') -> false"],
           "explanation": "1. hata target'i kucultmez. 2. hata harf farkini yok saymaz. 3. hata bos olmayan her listeye true der."},
          lang="ts", topics=("C00", "S05"))
testwrite("Test secs", "secs(lines) returns the test durations in seconds. Line: 'test,ms'.",
          ["['login,1500', 'sync,250'] -> [1.5, 0.25]", "[] -> []"], "secs",
          "function secs(lines: string[]): number[] {\n  return lines.map(line => Number(line.split(',')[1]) / 1000);\n}",
          ["function secs(lines: string[]): number[] {\n  return lines.map(line => Number(line.split(',')[1]) / 100);\n}",
           "function secs(lines: string[]): number[] {\n  return lines.map(line => Number(line.split(',')[0]) / 1000);\n}",
           "function secs(lines: string[]): number[] {\n  return lines.map(line => Math.round(Number(line.split(',')[1]) / 1000));\n}"],
          [[["login,1500", "sync,250"]], [[]], [["x,2000"]]],
          "Bug 1 divides by 100. Bug 2 reads the name instead of the ms (NaN). Bug 3 rounds (1.5 becomes 2).",
          {"title": "secs'i test et", "task": "secs(lines) test surelerini saniye olarak dondurur. Satir: 'test,ms'.",
           "rules": ["['login,1500', 'sync,250'] -> [1.5, 0.25]", "[] -> []"],
           "explanation": "1. hata 100'e boler. 2. hata ms yerine adi okur (NaN). 3. hata yuvarlar (1.5, 2 olur)."},
          lang="ts", topics=("C00", "S02"))

RUNS = ("CREATE TABLE test_runs (id INTEGER PRIMARY KEY, test_name TEXT, status TEXT, duration_ms INTEGER, device TEXT);\n"
        "INSERT INTO test_runs (test_name, status, duration_ms, device) VALUES\n"
        " ('login', 'PASS', 1200, 'tablet-1'), ('login', 'FAIL', 900, 'phone-1'), ('sync', 'PASS', 3400, 'tablet-1'),\n"
        " ('sync', 'PASS', 3100, 'phone-1'), ('boot', 'FAIL', 15000, 'cam-2'), ('boot', 'PASS', 14000, 'tablet-1'),\n"
        " ('search', 'PASS', 800, 'phone-1'), ('search', 'FAIL', 950, 'cam-2');")
DEVICES_SQL = ("CREATE TABLE devices (name TEXT PRIMARY KEY, model TEXT, battery INTEGER, online INTEGER);\n"
               "CREATE TABLE builds (id INTEGER PRIMARY KEY, device_name TEXT, version TEXT, result TEXT);\n"
               "INSERT INTO devices VALUES ('tablet-1', 'Tab S9', 55, 1), ('phone-1', 'Pixel 8', 12, 1), ('cam-2', 'Cam X', 8, 0), ('panel-3', 'Panel 10', 90, 1);\n"
               "INSERT INTO builds (device_name, version, result) VALUES ('tablet-1', '2.4.0', 'PASS'), ('phone-1', '2.4.0', 'FAIL'),\n"
               " ('cam-2', '2.4.0', 'FAIL'), ('tablet-1', '2.4.1', 'PASS'), ('panel-3', '2.4.1', 'PASS');")
sqlq("Failed runs", "Return the test_name and device of every FAIL run.", ["Table: test_runs", "Any order"], RUNS,
     "SELECT test_name, device FROM test_runs WHERE status = 'FAIL'",
     "WHERE keeps only the rows that match. Text values go in single quotes: status = 'FAIL'.",
     {"title": "Basarisiz kosular", "task": "Her FAIL kosusunun test_name ve device bilgisini dondur.", "rules": ["Tablo: test_runs", "Sira onemsiz"],
      "explanation": "WHERE sadece uyan satirlari tutar. Yazi degerleri tek tirnak icinde: status = 'FAIL'."})
sqlq("Slowest first", "Return test_name and duration_ms of all runs, slowest first.", ["Table: test_runs", "Order: duration_ms from big to small"], RUNS,
     "SELECT test_name, duration_ms FROM test_runs ORDER BY duration_ms DESC",
     "ORDER BY sorts the rows; DESC means big to small (ASC, the default, is small to big).",
     {"title": "En yavas once", "task": "Butun kosularin test_name ve duration_ms degerini en yavastan baslayarak dondur.", "rules": ["Tablo: test_runs", "Sira: duration_ms buyukten kucuge"],
      "explanation": "ORDER BY satirlari siralar; DESC buyukten kucuge demek (varsayilan ASC kucukten buyuge)."})
sqlq("Fails per test", "Return each test_name with how many times it failed (column name: fails).", ["Table: test_runs", "Only tests that failed at least once", "Any order"], RUNS,
     "SELECT test_name, COUNT(*) AS fails FROM test_runs WHERE status = 'FAIL' GROUP BY test_name",
     "This is the counter pattern in SQL: WHERE picks FAIL rows, GROUP BY makes one group per test, COUNT(*) counts each group.",
     {"title": "Test basina hata", "task": "Her test_name'i kac kez FAIL oldugu ile dondur (sutun adi: fails).", "rules": ["Tablo: test_runs", "Sadece en az bir kez FAIL olan testler", "Sira onemsiz"],
      "explanation": "Bu, SQL'deki sayac kalibi: WHERE FAIL satirlari secer, GROUP BY her test icin bir grup yapar, COUNT(*) her grubu sayar."})
sqlq("Average time per device", "Return each device with its average duration_ms (column name: avg_ms).", ["Table: test_runs", "Any order"], RUNS,
     "SELECT device, AVG(duration_ms) AS avg_ms FROM test_runs GROUP BY device",
     "GROUP BY device makes one row per device; AVG() takes the average inside each group.",
     {"title": "Cihaz basina ortalama sure", "task": "Her cihazi ortalama duration_ms degeriyle dondur (sutun adi: avg_ms).", "rules": ["Tablo: test_runs", "Sira onemsiz"],
      "explanation": "GROUP BY device her cihaz icin bir satir yapar; AVG() her grubun ortalamasini alir."})
sqlq("Low battery devices", "Return the name and battery of online devices with battery below 20.", ["Table: devices (online: 1 = yes, 0 = no)", "Any order"], DEVICES_SQL,
     "SELECT name, battery FROM devices WHERE battery < 20 AND online = 1",
     "AND needs both conditions. cam-2 has a low battery but is offline, so it is not in the result.",
     {"title": "Pili dusuk cihazlar", "task": "Pili 20'nin altinda olan ve online olan cihazlarin name ve battery bilgisini dondur.", "rules": ["Tablo: devices (online: 1 = evet, 0 = hayir)", "Sira onemsiz"],
      "explanation": "AND iki sartin ikisini de ister. cam-2'nin pili dusuk ama offline, o yuzden sonucta yok."})
sqlq("Builds with device model", "Return the device_name, model and result of every build of version 2.4.0.", ["Tables: builds, devices (builds.device_name = devices.name)", "Any order"], DEVICES_SQL,
     "SELECT builds.device_name, devices.model, builds.result FROM builds JOIN devices ON builds.device_name = devices.name WHERE builds.version = '2.4.0'",
     "JOIN puts two tables side by side where the ON condition matches. Write table.column so it is clear which table a column comes from.",
     {"title": "Cihaz modeliyle build'ler", "task": "2.4.0 surumundeki her build icin device_name, model ve result dondur.", "rules": ["Tablolar: builds, devices (builds.device_name = devices.name)", "Sira onemsiz"],
      "explanation": "JOIN, ON sarti uyan yerde iki tabloyu yan yana koyar. Sutunun hangi tablodan geldigi belli olsun diye tablo.sutun yaz."})
sqlq("How many runs", "Return how many runs each status has (columns: status, runs), most runs first.", ["Table: test_runs", "Order: runs from big to small"], RUNS,
     "SELECT status, COUNT(*) AS runs FROM test_runs GROUP BY status ORDER BY runs DESC",
     "GROUP BY status gives one row for PASS and one for FAIL; ORDER BY runs DESC puts the bigger count first.",
     {"title": "Kac kosu", "task": "Her status'un kac kosusu oldugunu dondur (sutunlar: status, runs), en cok olan once.", "rules": ["Tablo: test_runs", "Sira: runs buyukten kucuge"],
      "explanation": "GROUP BY status PASS ve FAIL icin birer satir verir; ORDER BY runs DESC buyuk sayiyi once koyar."})
sqlq("Devices that never failed", "Return the names of devices that have no FAIL build.", ["Tables: devices, builds", "Any order"], DEVICES_SQL,
     "SELECT name FROM devices WHERE name NOT IN (SELECT device_name FROM builds WHERE result = 'FAIL')",
     "The inner SELECT finds devices with a FAIL; NOT IN keeps the others. Same idea as 'not in' in Python.",
     {"title": "Hic FAIL olmayan cihazlar", "task": "Hic FAIL build'i olmayan cihazlarin adlarini dondur.", "rules": ["Tablolar: devices, builds", "Sira onemsiz"],
      "explanation": "Icteki SELECT FAIL'i olan cihazlari bulur; NOT IN digerlerini tutar. Python'daki 'not in' ile ayni fikir."})


# ---------------------------------------------------------------- verify everything, write seed.json
good, bad = [], []
seen = set()
for q in OUT:
    if q["id"] in seen:
        continue
    seen.add(q["id"])
    why = quiz_app.validate(dict(q), q["qtype"], q["lang"])
    (bad if why else good).append((q, why))
for q, why in bad:
    print("REJECTED:", q["title"], "->", why)
# The app shows English (interview language). The Turkish originals stay in q["tr"] for the "Turkce" button.
EN = json.load(open(os.path.join(HERE, "seed_en.json"), encoding="utf-8"))
missing = set()


def en(text):
    base, tail = (text[:-4], " (2)") if text.endswith(" (2)") else (text, "")
    if base in EN:
        return EN[base] + tail
    missing.add(base)
    return text


final = []
for q, _ in good:
    if q.get("tr"):                       # written in English already, Turkish given by hand
        q["id"] = q["id"].replace("seed-", "seeden-")
        final.append(q)
        continue
    tr = {k: q[k] for k in ("title", "question", "task", "rules", "explanation", "options") if q.get(k)}
    for k in ("title", "question", "task", "explanation"):
        if q.get(k):
            q[k] = en(q[k])
    if q.get("rules"):
        q["rules"] = [en(r) for r in q["rules"]]
    if q.get("options"):
        q["options"] = [EN.get(o, o) for o in q["options"]]
    q["tr"] = tr
    q["id"] = q["id"].replace("seed-", "seeden-")
    final.append(q)
print("not in seed_en.json (kept as is):", sorted(missing))
json.dump(final, open(os.path.join(HERE, "seed.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
from collections import Counter  # noqa: E402  (only for this report)
print(len(good), "questions ->", "seed.json", Counter((q["qtype"], q["lang"]) for q, _ in good))
