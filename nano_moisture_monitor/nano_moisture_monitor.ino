// SIT210 - Embedded Systems Development
// Task 11.1P - Smart Garden Moisture Monitor

const int MOISTURE_PIN = A0;

// --- Change these ---
const char *WIFI_SSID   = "NETWORK NAME";
const char *WIFI_PASS   = "NETWORK PASSWORD";
const char *FLASK_HOST  = "SERVER IP ADDRESS";  // IP address of the PC/Pi running Flask
const int FLASK_PORT    = 5000;
const char *DEVICE_ID   = "DEVICE ID";

// Calibrate from Serial Monitor "raw" values:
const int DRY_VALUE = 20;   // measured in air (under 20)
const int WET_VALUE = 450;  // dip probes in water and replace with your reading

const unsigned long READING_INTERVAL_MS = 30000;
// ---


// Sends an AT command to the ESP8266 and mirrors its reply to Serial Monitor.
void sendAT(const char *cmd, unsigned long waitMs = 2000) {
  Serial1.print(cmd);
  Serial1.print("\r\n");
  delay(waitMs);
  while (Serial1.available()) {
    Serial.write(Serial1.read());
  }
}


// Reads any pending bytes from the ESP8266 and writes them to Serial Monitor.
void forwardEspResponses() {
  while (Serial1.available()) {
    Serial.write(Serial1.read());
  }
}

// waitForEspResponses()
// Keeps reading ESP8266 output until quiet for 500 ms (or timeout).
void waitForEspResponses(unsigned long timeoutMs = 5000) {
  unsigned long start = millis();
  unsigned long lastByte = millis();

  while (millis() - start < timeoutMs) {
    if (Serial1.available()) {
      forwardEspResponses();
      lastByte = millis();
    } else if (millis() - lastByte >= 500) {
      break;
    }
  }
}


// Reads analogue value from the moisture sensor on A0.
int readMoistureRaw() {
  return analogRead(MOISTURE_PIN);
}


// Maps the raw sensor value to a 0-100% moisture reading.
int readMoisturePercent(int raw) {
  int pct = map(raw, DRY_VALUE, WET_VALUE, 0, 100);
  return constrain(pct, 0, 100);
}


// Builds the JSON body for the Flask webhook.
String buildJsonPayload(int raw, int pct) {
  return "{\"device_id\":\"" + String(DEVICE_ID) +
         "\",\"moisture_raw\":" + raw +
         ",\"moisture_percent\":" + pct + "}";
}

// buildHttpPost()
// Builds the full HTTP POST request sent through the ESP8266.
String buildHttpPost(const String &json) {
  String http = "POST /moisture-readings HTTP/1.1\r\n";
  http += "Host: " + String(FLASK_HOST) + ":" + String(FLASK_PORT) + "\r\n";
  http += "Content-Type: application/json\r\n";
  http += "Content-Length: " + String(json.length()) + "\r\n";
  http += "Connection: close\r\n\r\n";
  http += json;
  return http;
}

// initEsp8266()
// Initializes the ESP8266 and connects it to Wi-Fi.
void initEsp8266() {
  sendAT("AT");
  sendAT("ATE0");
  sendAT("AT+CWMODE=1");

  String join = String("AT+CWJAP=\"") + WIFI_SSID + "\",\"" + WIFI_PASS + "\"";
  sendAT(join.c_str(), 15000);
}

// sendReading()
// Reads the sensor, prints the value, and POSTs the reading to Flask.
void sendReading() {
  int raw = readMoistureRaw();
  int pct = readMoisturePercent(raw);

  Serial.print("Moisture: ");
  Serial.print(pct);
  Serial.print("% (raw: ");
  Serial.print(raw);
  Serial.println(")");

  String json = buildJsonPayload(raw, pct);
  String http = buildHttpPost(json);

  sendAT("AT+CIPMUX=0");
  sendAT(("AT+CIPSTART=\"TCP\",\"" + String(FLASK_HOST) + "\"," + String(FLASK_PORT)).c_str(), 5000);

  Serial1.print("AT+CIPSEND=");
  Serial1.println(http.length());
  delay(500);
  Serial1.print(http);
  waitForEspResponses();

  // Flask sends "Connection: close", so the server closes the link before unit does.
  // AT+CIPCLOSE here often returns ERROR even though the POST succeeded.
  Serial.println("POST complete.");
}

// setup()
// Configures serial ports and connects the ESP8266 to Wi-Fi.
void setup() {
  Serial.begin(115200);
  Serial1.begin(115200);
  delay(1000);

  initEsp8266();

  Serial.print("Initial moisture raw: ");
  Serial.println(readMoistureRaw());
  Serial.println("System ready.");
}

// loop()
// Sends a moisture reading to Flask at regular intervals.
void loop() {
  static unsigned long lastReading = 0;
  if (millis() - lastReading >= READING_INTERVAL_MS) {
    lastReading = millis();
    sendReading();
  }
}
