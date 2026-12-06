# aparat-dl

دانلود ویدیو و لیست پخش آپارات با رابط ترمینال تمام صفحه (TUI) یا رابط گرافیکی PyQt5.

فورکی از [alibakhtiari/aparat_playlist_downloader](https://github.com/alibakhtiari/aparat_playlist_downloader) است؛ رابط خط فرمان قدیمی با یک TUI بدون وابستگی اضافی جایگزین شده است.

[English](README.md) · [فارسی](README.fa.md)

## ویژگی‌ها

- پشتیبانی از لینک یا شناسه لیست پخش و ویدیو، تشخیص موازی کیفیت و جایگزینی خودکار.
- دانلود مستقیم یا خروجی لینک `.txt` برای IDM / aria2.
- رابط ترمینال تمام صفحه و کیبوردی برای ویندوز، لینوکس و مک (فقط به `requests` نیاز دارد).
- رابط گرافیکی اختیاری PyQt5 با چیدمان راست به چپ فارسی.

## نصب

```bash
git clone https://github.com/SMHO179/aparat-dl.git
cd aparat-dl
pip install -r requirements.txt
pip install -e .        # اختیاری: ثبت دستورات aparat-tui و aparat-gui
```

به Python 3.8 یا بالاتر نیاز است.

## استفاده

```bash
python tui.py           # یا: aparat-tui
python gui.py           # یا: aparat-gui
```

در TUI شناسه، هش یا لینک را وارد کرده و **Enter** بزنید؛ کیفیت را با **←/→**، عملیات را با **A** و پوشه خروجی را با **D** تغییر دهید و با **Enter** شروع کنید. **↑/↓** فهرست ویدیوها را جابجا میکند، **C** دانلود را لغو میکند، **B** بازگشت و **Esc** خروج است.

## تست

```bash
python -m unittest discover -s tests -v
```

## مجوز

MIT © Ali Bakhtiari؛ نگهداری فورک توسط [SMHO179](https://github.com/SMHO179).
