"""Воспроизводимое получение общедоступного UCI-набора для CI."""

import hashlib  # Проверка оригинала.
import io  # Чтение Excel из памяти.
import urllib.request  # Загрузка открытого набора.
import zipfile  # Распаковка UCI ZIP.
import pandas as pd  # Табличные данные.
from sklearn.model_selection import train_test_split  # Воспроизводимые выборки.
from app.common import ROOT, TARGET, FEATURES, matrix, write_json  # Схема проекта.

URL = "https://archive.ics.uci.edu/static/public/350/default+of+credit+card+clients.zip"  # Официальный UCI.
SHA256 = "56c885f84457f6680f8438f02bfcdac9579323d8a94465ee5f26e32baa727602"  # Из предыдущего проекта.


def main():
    archive = urllib.request.urlopen(
        URL, timeout=60
    ).read()  # Загружаем без учётных данных.
    if (
        hashlib.sha256(archive).hexdigest() != SHA256
    ):  # Не подменяем зафиксированные данные новой версией.
        raise ValueError("UCI source hash changed")
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:  # Открываем оригинал.
        name = next(n for n in bundle.namelist() if n.endswith(".xls"))  # Файл Excel.
        frame = pd.read_excel(
            io.BytesIO(bundle.read(name)), header=1
        )  # Первая строка содержит X1..X23.
    frame.columns = frame.columns.str.strip()  # Чистим заголовки.
    frame = frame.rename(
        columns={"default payment next month": TARGET}
    )  # Единое имя цели.
    assert set(frame.columns) == set(["ID", *FEATURES, TARGET])  # Проверяем всю схему.
    assert not frame.ID.duplicated().any()  # Один клиент не попадёт в обе части.
    frame["EDUCATION"] = frame.EDUCATION.replace(
        {0: 4, 5: 4, 6: 4}
    )  # Неизвестные коды → другое.
    frame["MARRIAGE"] = frame.MARRIAGE.replace({0: 3})  # Неизвестный статус → другое.
    matrix(frame)  # Проверяем конечность признаков.
    train, test = train_test_split(
        frame, test_size=0.2, random_state=42, stratify=frame[TARGET]
    )  # Как в первом проекте.
    reference, current = train_test_split(
        test, test_size=0.5, random_state=17, stratify=test[TARGET]
    )  # Отложенные пакеты для демонстрации мониторинга.
    folder = ROOT / "data"  # Каталог версий.
    folder.mkdir(exist_ok=True)  # Создаём при первом запуске.
    for name, data in {
        "train": train,
        "test": test,
        "reference": reference,
        "current": current,
    }.items():  # Четыре набора.
        data.to_csv(
            folder / f"{name}.csv", index=False
        )  # Записываем без служебного индекса.
    write_json(
        folder / "source.json",
        {
            "url": URL,
            "sha256": SHA256,
            "rows": len(frame),
            "license": "CC BY 4.0",
            "split_seed": 42,
            "monitor_seed": 17,
        },
    )  # Паспорт данных.


if __name__ == "__main__":
    main()  # Вход для CI.
