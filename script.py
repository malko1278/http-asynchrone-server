#!/usr/bin/env python3

import json
import threading
import time
from datetime import datetime, timezone
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from urllib.request import urlopen
from typing import Dict, List, Optional, Any

# ============================
# КОНСТАНТЫ
# ============================

PORT = 8000
REFRESH_INTERVAL_SECONDS = 15 * 60  # 15 minutes

# ============================
# КЛИЕНТ OPEN-METEO (чисто функциональный)
# ============================

def fetch_current_weather_from_open_meteo(lat: float, lon: float) -> Dict[str, float]:
    """Получает текущую погоду с Open-Meteo."""
    url = (
        f"https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat}&longitude={lon}"
        f"&current=temperature_2m,wind_speed_10m,pressure_msl"
        f"&timezone=UTC"
    )
    with urlopen(url, timeout=10) as resp:
        data = json.load(resp)
    cur = data["current"]
    return {
        "temperature": cur["temperature_2m"],
        "wind_speed": cur["wind_speed_10m"],
        "pressure": cur["pressure_msl"]
    }

def fetch_hourly_forecast_from_open_meteo(lat: float, lon: float) -> List[Dict[str, Any]]:
    """Получает почасовой прогноз на 24 часа."""
    url = (
        f"https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat}&longitude={lon}"
        f"&hourly=temperature_2m,relative_humidity_2m,wind_speed_10m,precipitation"
        f"&timezone=UTC"
        f"&forecast_days=1"
    )
    with urlopen(url, timeout=10) as resp:
        data = json.load(resp)
    hourly = data["hourly"]
    times = [datetime.fromisoformat(t.replace("Z", "+00:00")).replace(tzinfo=timezone.utc).isoformat() for t in hourly["time"]]
    n = len(times)
    humidity = hourly.get("relative_humidity_2m", [None] * n)
    return [
        {
            "time": times[i],
            "temperature": hourly["temperature_2m"][i],
            "humidity": humidity[i],
            "wind_speed": hourly["wind_speed_10m"][i],
            "precipitation": hourly["precipitation"][i],
        }
        for i in range(n)
    ]

# ============================
# ХРАНЕНИЕ ГОРОДОВ
# ============================

class CityStore:
    """Управляет отслеживаемыми городами с поддержкой нескольких пользователей (опционально)."""
    def __init__(self):
        self._data: Dict[Optional[str], Dict[str, dict]] = {None: {}}
        self._lock = threading.Lock()

    def get_user_cities(self, user_id: Optional[str]) -> Dict[str, dict]:
        with self._lock:
            if user_id is not None and user_id not in self._data:
                self._data[user_id] = {}
            return self._data[user_id] if user_id is not None else self._data[None]

    def add_city(self, user_id: Optional[str], city_name: str, lat: float, lon: float, forecast: List[dict]):
        cities = self.get_user_cities(user_id)
        cities[city_name] = {"lat": lat, "lon": lon, "forecast": forecast}

    def list_cities(self, user_id: Optional[str]) -> List[str]:
        return list(self.get_user_cities(user_id).keys())

    def get_forecast(self, user_id: Optional[str], city_name: str) -> Optional[List[dict]]:
        cities = self.get_user_cities(user_id)
        return cities.get(city_name, {}).get("forecast")

    def update_all_forecasts(self):
        """Обновляет прогнозы для всех пользователей."""
        with self._lock:
            for user_dict in self._data.values():
                for city, info in list(user_dict.items()):
                    try:
                        new_forecast = fetch_hourly_forecast_from_open_meteo(info["lat"], info["lon"])
                        user_dict[city]["forecast"] = new_forecast
                    except Exception:
                        pass

# ====================================
# ФОНОВОЕ ОБНОВЛЕНИЕ
# ====================================

class BackgroundRefresher(threading.Thread):
    def __init__(self, store: CityStore, interval: int):
        super().__init__(daemon=True)
        self.store = store
        self.interval = interval

    def run(self):
        while True:
            time.sleep(self.interval)
            self.store.update_all_forecasts()

# ===================================
# HTTP-СЕРВЕР
# ===================================

class WeatherRequestHandler(BaseHTTPRequestHandler):
    store: CityStore = None  # sera injecté

    def send_json_response(self, data: dict, status: int = 200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(json.dumps(data, ensure_ascii=False, indent=2).encode())

    def read_json_body(self) -> dict:
        content_len = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(content_len)
        return json.loads(raw) if raw else {}

    def do_POST(self):
        if self.path == "/register":
            req = self.read_json_body()
            user_id = str(req.get("user_id", "")).strip() or str(int(time.time() * 1e6))
            self.send_json_response({"user_id": user_id})
        elif self.path == "/weather/current":
            req = self.read_json_body()
            try:
                lat, lon = float(req["latitude"]), float(req["longitude"])
                data = fetch_current_weather_from_open_meteo(lat, lon)
                self.send_json_response(data)
            except Exception as e:
                self.send_json_response({"error": str(e)}, 400)
        elif self.path == "/cities":
            req = self.read_json_body()
            try:
                city_name = str(req["city_name"]).strip()
                lat, lon = float(req["latitude"]), float(req["longitude"])
                user_id = req.get("user_id")
                forecast = fetch_hourly_forecast_from_open_meteo(lat, lon)
                self.store.add_city(user_id, city_name, lat, lon, forecast)
                self.send_json_response({"status": "added", "city": city_name})
            except Exception as e:
                self.send_json_response({"error": str(e)}, 400)
        else:
            self.send_json_response({"error": "Not found"}, 404)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/cities":
            query = parse_qs(parsed.query)
            user_id = query.get("user_id", [None])[0]
            cities = self.store.list_cities(user_id)
            self.send_json_response(cities)

        elif path.startswith("/forecast/"):
            parts = path.split("/", 2)
            if len(parts) < 3:
                self.send_json_response({"error": "Missing city name"}, 400)
                return
            city_name = parts[2]
            query = parse_qs(parsed.query)
            user_id = query.get("user_id", [None])[0]
            time_iso = query.get("time", [None])[0]
            if not time_iso:
                self.send_json_response({"error": "Missing 'time' parameter (ISO format)"}, 400)
                return

            try:
                target_time = datetime.fromisoformat(time_iso.replace("Z", "+00:00")).replace(tzinfo=timezone.utc)
            except ValueError:
                self.send_json_response({"error": "Invalid ISO datetime"}, 400)
                return

            include_temp = query.get("temperature", ["true"])[0].lower() in ("1", "true")
            include_hum = query.get("humidity", ["false"])[0].lower() in ("1", "true")
            include_wind = query.get("wind_speed", ["true"])[0].lower() in ("1", "true")
            include_prec = query.get("precipitation", ["false"])[0].lower() in ("1", "true")

            forecast_list = self.store.get_forecast(user_id, city_name)
            if forecast_list is None:
                self.send_json_response({"error": "City not tracked"}, 404)
                return

            best = min(forecast_list, key=lambda e: abs(
                datetime.fromisoformat(e["time"]) - target_time
            ).total_seconds())

            result = {"time": target_time.isoformat()}
            if include_temp: result["temperature"] = best["temperature"]
            if include_hum: result["humidity"] = best["humidity"]
            if include_wind: result["wind_speed"] = best["wind_speed"]
            if include_prec: result["precipitation"] = best["precipitation"]

            self.send_json_response({"city_name": city_name, "forecast": [result]})
        else:
            self.send_json_response({"error": "Not found"}, 404)

    def log_message(self, fmt, *args):
        pass

# ============================
# ТОЧКА ВХОДА
# ============================

if __name__ == "__main__":
    store = CityStore()
    WeatherRequestHandler.store = store
    refresher = BackgroundRefresher(store, REFRESH_INTERVAL_SECONDS)
    refresher.start()

    server = HTTPServer(("127.0.0.1", PORT), WeatherRequestHandler)
    print(f"Сервер запущен на http://127.0.0.1:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановка сервера.")
        server.shutdown()
