import unittest
import threading
import time
import json
import sys
import os
from urllib.request import urlopen, Request
from urllib.parse import urlencode
from http.server import HTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from script import WeatherRequestHandler, CityStore, BackgroundRefresher

BASE_URL = "http://127.0.0.1:8080"


def post_json(path: str, payload: dict) -> dict:
    req = Request(
        BASE_URL + path,
        json.dumps(payload).encode(),
        {"Content-Type": "application/json"}
    )
    with urlopen(req, timeout=10) as resp:
        return json.load(resp)


def get_json(path: str, params: dict = None) -> dict:
    url = BASE_URL + path
    if params:
        url += "?" + urlencode({k: str(v) for k, v in params.items()})
    with urlopen(url, timeout=10) as resp:
        return json.load(resp)


def run_demo():
    print("Запуск демо-сервера...")

    store = CityStore()
    WeatherRequestHandler.store = store
    server = HTTPServer(("127.0.0.1", 8080), WeatherRequestHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    time.sleep(0.5)

    try:
        # Текущая погода в Москве
        print("\n  Текущая погода в Москве:")
        moscow_weather = post_json("/weather/current", {
            "latitude": 55.7558,
            "longitude": 37.6176
        })
        print(f"   Температура : {moscow_weather['temperature']:.1f} °C")
        print(f"   Ветер        : {moscow_weather['wind_speed']:.1f} м/с")
        print(f"   Давление     : {moscow_weather['pressure']:.0f} гПа")

        # Добавление городов для отслеживания
        print("\n Добавление городов для отслеживания...")
        post_json("/cities", {"city_name": "Saint-Petersburg", "latitude": 59.9343, "longitude": 30.3351})
        post_json("/cities", {"city_name": "Novosibirsk", "latitude": 55.0084, "longitude": 82.9357})
        time.sleep(0.3)

        # Полный прогноз для Санкт-Петербурга
        now_iso = time.strftime("%Y-%m-%dT%H:00:00Z", time.gmtime())
        print("\n  Полный прогноз для Санкт-Петербурга (сейчас):")
        spb_forecast = get_json("/forecast/Saint-Petersburg", {
            "time": now_iso,
            "temperature": "true",
            "humidity": "true",
            "wind_speed": "true",
            "precipitation": "true"
        })
        entry = spb_forecast["forecast"][0]
        print(f"   Температура     : {entry.get('temperature', 'Н/Д')}")
        print(f"   Влажность       : {entry.get('humidity', 'Н/Д')} %")
        print(f"   Ветер           : {entry.get('wind_speed', 'Н/Д')} м/с")
        print(f"   Осадки          : {entry.get('precipitation', 'Н/Д')} мм")

        # Минимальный прогноз для Новосибирска
        print("\n Минимальный прогноз для Новосибирска (температура + ветер):")
        novos_forecast = get_json("/forecast/Novosibirsk", {
            "time": now_iso,
            "temperature": "true",
            "humidity": "false",
            "wind_speed": "true",
            "precipitation": "false"
        })
        entry = novos_forecast["forecast"][0]
        print(f"   Температура : {entry['temperature']:.1f} °C")
        print(f"   Ветер       : {entry['wind_speed']:.1f} м/с")

    finally:
        server.shutdown()
        server.server_close()
        print("\n Демо-сервер остановлен.")


class TestRussianCitiesWeatherAPI(unittest.TestCase):
    server = None
    thread = None

    @classmethod
    def setUpClass(cls):
        store = CityStore()
        WeatherRequestHandler.store = store
        cls.server = HTTPServer(("127.0.0.1", 8080), WeatherRequestHandler)
        refresher = BackgroundRefresher(store, 900)
        refresher.start()
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        time.sleep(0.5)

    @classmethod
    def tearDownClass(cls):
        if cls.server:
            cls.server.shutdown()
            cls.server.server_close()

    def test_1_add_three_russian_cities(self):
        cities = [
            ("Moscow", 55.7558, 37.6176),
            ("Saint-Petersburg", 59.9343, 30.3351),
            ("Novosibirsk", 55.0084, 82.9357)
        ]
        for name, lat, lon in cities:
            response = post_json("/cities", {"city_name": name, "latitude": lat, "longitude": lon})
            self.assertEqual(response["city"], name)

    def test_2_list_includes_all_three_cities(self):
        cities = get_json("/cities")
        expected = {"Moscow", "Saint-Petersburg", "Novosibirsk"}
        self.assertTrue(expected.issubset(set(cities)))

    def test_3_current_weather_for_moscow(self):
        weather = post_json("/weather/current", {"latitude": 55.7558, "longitude": 37.6176})
        self.assertIn("temperature", weather)
        self.assertIsInstance(weather["temperature"], (int, float))

    def test_4_forecast_with_all_params_for_saint_petersburg(self):
        now_iso = time.strftime("%Y-%m-%dT%H:00:00Z", time.gmtime())
        forecast = get_json("/forecast/Saint-Petersburg", {
            "time": now_iso,
            "temperature": "true",
            "humidity": "true",
            "wind_speed": "true",
            "precipitation": "true"
        })
        entry = forecast["forecast"][0]
        self.assertIn("temperature", entry)
        self.assertIn("humidity", entry)

    def test_5_forecast_minimal_for_novosibirsk(self):
        now_iso = time.strftime("%Y-%m-%dT%H:00:00Z", time.gmtime())
        forecast = get_json("/forecast/Novosibirsk", {
            "time": now_iso,
            "temperature": "true",
            "wind_speed": "true"
        })
        entry = forecast["forecast"][0]
        self.assertIn("temperature", entry)
        self.assertIn("wind_speed", entry)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--demo":
        run_demo()
    else:
        unittest.main(verbosity=2)
