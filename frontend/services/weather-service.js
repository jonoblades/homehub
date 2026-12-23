import { apiClient } from "./api-client.js";

export class WeatherService {
  getWeather(options = {}) {
    return apiClient.get("/api/weather", options);
  }

  getSettings(options = {}) {
    return apiClient.get("/api/weather/settings", options);
  }

  updateSettings(settings, options = {}) {
    return apiClient.patch("/api/weather/settings", settings, options);
  }
}
