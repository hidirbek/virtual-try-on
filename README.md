# DILMUSS — kiymasdan kiyib koʻrish

Mijoz kiyimni tanlaydi, suratga tushadi va yarim daqiqada oʻzini shu kiyimda koʻradi.
Hammasi shu kompyuterning videokartasida ishlaydi: oylik toʻlov yoʻq, suratlar hech qayerga
saqlanmaydi.

Ikki xil koʻrinishi bor, ikkalasi bitta dasturdan ishlaydi va bitta navbatni boʻlishadi:

- **Kiosk** — doʻkondagi ekran va kamera (`Kioskni ochish.bat`).
- **Telegram bot** — mijoz oʻz telefonidan surat yuboradi (`Botni ochish.bat`).

## Modellar

| Boʻlim | Model | Litsenziya | Bitta surat* |
|---|---|---|---|
| Ust kiyimlar | [FASHN VTON v1.5](https://github.com/fashn-AI/fashn-vton-1.5) | Apache-2.0 | ~33 soniya |
| Koʻylaklar | [FLUX.2 klein 4B](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B) | Apache-2.0 | 13–18 soniya |

\* RTX 4060 Laptop (8 GB), zaryadkaga ulangan holda oʻlchangan.

Videokarta bir vaqtda bitta modelni sigʻdiradi; boʻlim almashganda dastur ularni oʻzi almashtiradi.

## Nima kerak

- Windows 10/11, NVIDIA videokarta (kamida 8 GB videoxotira), 16 GB RAM
- Python 3.10 yoki yangiroq (3.13 da sinalgan), Git
- Diskda taxminan 30 GB boʻsh joy (modellar ~21 GB)
- Faqat sinovlar uchun: Node.js va Microsoft Edge

## Oʻrnatish

Model fayllari bu omborda yoʻq — ular alohida yuklanadi.

```powershell
git clone https://github.com/hidirbek/virtual-try-on.git
cd virtual-try-on

python -m venv .venv
.venv\Scripts\python.exe -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128

# Ust kiyimlar modeli: kodi va fayllari (~2 GB)
git clone https://github.com/fashn-AI/fashn-vton-1.5.git
.venv\Scripts\python.exe -m pip install -e fashn-vton-1.5
.venv\Scripts\python.exe fashn-vton-1.5\scripts\download_weights.py --weights-dir weights

.venv\Scripts\python.exe -m pip install -r requirements.txt

# Koʻylaklar modeli (~15 GB)
.venv\Scripts\python.exe -I app\flux_download.py --out weights\flux2-klein-4b
```

Keyin `Koylaklarni tayyorlash.bat` ni bir marta ishga tushiring: u koʻylaklar modelini ixcham
shaklga oʻtkazadi va katalogdagi koʻylaklarni tayyorlaydi.

## Ishga tushirish

- **Kiosk:** `Kioskni ochish.bat` — brauzerda `http://localhost:8000` ochiladi.
- **Bot:** `Botni ochish.bat`. Birinchi marta u Telegram'dagi @BotFather bergan kalitni soʻraydi
  va `bot_token.txt` fayliga saqlaydi. Bu fayl maxfiy: uni hech kimga yubormang va GitHub'ga
  yuklamang (`.gitignore` da turibdi).

Kalit saqlangan boʻlsa, kiosk ochilganda bot ham oʻzi ishga tushadi. Oyna ochiq turgan paytda
ishlaydi; kompyuter oʻchsa, bot javob bermaydi.

Bot sozlamalari `bot_sozlamalar.json` da (birinchi ishga tushganda oʻzi yaratiladi):

```json
{
  "kunlik_limit": 10,
  "dokon_haqida": "Manzil va telefon — natija surati ostida chiqadi"
}
```

## Tashqi manzil (boshqa doʻkonlardagi ekranlar uchun)

Kiosk odatda faqat oʻzi turgan kompyuterda ochiladi. Boshqa binodagi ekranlar unga
`https://oyna.dilmuss.uz` orqali kiradi:

```
doʻkon ekrani → oyna.dilmuss.uz (Caddy, HTTPS) → oyna-tunnel konteyneri → SSH → ofis kompyuteri
```

- Ofis kompyuteri serverga oʻzi ulanib turadi; routerda port ochilmaydi, doimiy IP kerak emas.
- Tashqaridan kirgan har bir qurilma bir marta **kirish kalitini** kiritadi (`oyna_kalit.txt`,
  birinchi ishga tushganda oʻzi yaratiladi) va bir yil eslab qoladi. Faylni oʻchirib, dasturni
  qayta ochsangiz, yangi kalit yaratiladi va barcha qurilmalar qaytadan soʻraladi.
- Shu kompyuterning oʻz ekrani va Telegram bot kalitsiz ishlayveradi.
- Kompyuter oʻchiq boʻlsa, manzilda "Oyna hozir ishlamayapti" sahifasi chiqadi.

Server tomoni `deploy/oyna-tunnel/` da (konteyner va Caddy bloki). Kompyuter tomoniga ikkita
narsa kerak, ikkalasi ham gitda yoʻq:

- `oyna_ulanish.json` — server manzili va portlar (namunasi `app/door.py` boshida);
- SSH kaliti va serverning ochiq kaliti (`~/.ssh/dilmuss_oyna_tunnel`,
  `~/.ssh/dilmuss_oyna_known_hosts`). Kalitning ochiq qismi serverdagi
  `/opt/oyna/keys/authorized_keys` da turadi va faqat bitta portni ochishga yaraydi.

`oyna_ulanish.json` boʻlmasa, dastur avvalgidek faqat shu kompyuterda ishlaydi.

## Katalog

Kiyimlar roʻyxati `katalog/catalog.json` da, suratlari `katalog/images/` da. Yangi koʻylak
qoʻshilganda yoki uning `prompt` matni oʻzgarganda kioskni yopib, `Koylaklarni tayyorlash.bat`
ni qayta ishga tushirish kerak.

Kiyim surati: kiyimning oʻzi, tekis fonda, narx yorligʻi va yozuvsiz.

## Mijoz surati

- kadrda bitta odam, tik turgan holda, yorugʻlik yetarli;
- ust kiyim uchun boshdan songacha, koʻylak uchun boshdan oyoqqacha.

Bot yaroqsiz suratni (selfi, yotiq surat, oyoqlar koʻrinmaydigan surat) navbatga qoʻymasdan
qaytaradi.

## Sinovlar

Ikkalasi ham ishlab turgan kioskka ulanadi va videokartada haqiqiy surat chiqaradi.

```powershell
# Bot: Telegram oʻrniga shu kompyuterdagi soxta server ishlatiladi
.venv\Scripts\python.exe -I -X utf8 app\tests\bot_flow_test.py <odam suratlari papkasi> <natija papkasi>

# Kiosk: soxta kamerali Edge
node app\tests\camera_flow_test.mjs <msedge.exe> <profil papkasi> <cam.mjpeg> <natija papkasi>

# Tashqi manzil: kalit tekshiruvi va oyna.dilmuss.uz orqali bitta haqiqiy surat
.venv\Scripts\python.exe -I -X utf8 app\tests\door_test.py <odam surati> <natija papkasi>
```

## Bilib qoʻyish kerak

- Natija taxminiy: rang xiraroq chiqishi, uzunlik biroz farq qilishi mumkin.
- Koʻylaklar boʻlimida poyabzal oʻzgaradi, mijozning oʻz kiyimidagi baʼzi detallar qolib ketadi.
- Shimlar ishonchli chiqmaydi, shuning uchun katalogda yoʻq. Uzun palto va kardiganlar ust
  kiyimlar boʻlimida haqiqiysidan kaltaroq chiqishi mumkin.
- Bitta videokarta bir vaqtda bitta surat ishlaydi; qolganlar navbatda kutadi.
