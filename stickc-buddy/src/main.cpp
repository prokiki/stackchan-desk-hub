#include <M5StickCPlus.h>
#include <M5HatMiniJoyC.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <driver/i2s.h>
#include <esp_sleep.h>
#include "secrets.h"

// Hardware pins for M5StickC Plus 1.1 (ESP32-PICO-D4)
static constexpr int PIN_LED       = 10;
static constexpr int PIN_MIC_CLK   = 0;
static constexpr int PIN_MIC_DATA  = 34;
static constexpr int PIN_HAT_SDA   = 0;   // Shared with PDM mic CLK -> time-shared cleanly!
static constexpr int PIN_HAT_SCL   = 26;
static constexpr int I2S_RATE      = 16000;
static constexpr size_t CHUNK_BYTES = 2048; // 64 ms at 16 kHz 16-bit mono
static constexpr int NUM_PAGES     = 9;   // 0=Dash, 1=Mode, 2=Theme, 3=Speaker, 4=RobotHead, 5=Cluster, 6=RogVision, 7=Aquarium, 8=Energy

enum JoyHatType { JOY_NONE = 0, JOY_MINI = 1, JOY_HAT = 2, JOY_DUAL = 3 };

static const char* THEMES[] = {"neon", "cat", "cyber", "pixel", "cream"};
static constexpr int NUM_THEMES = 5;

static const char* MUSIC_MODES[] = {"neon", "cyber", "vu", "warm", "off"};
static constexpr int NUM_MUSIC_MODES = 5;

struct SpeakerOpt {
  const char* label;
  const char* sub;
  const char* output;
  const char* target;
};
static const SpeakerOpt SPEAKERS[] = {
    {"LIVING 1",  "HomePod Living #1", "hybrid",  "living"},
    {"LIVING 2",  "HomePod Living #2", "hybrid",  "living2"},
    {"BEDROOM 1", "HomePod Bedroom #1", "hybrid", "bedroom"},
    {"BEDROOM 2", "HomePod Bedroom #2", "hybrid", "bedroom2"},
    {"STACKCHAN", "Built-in Speaker",  "builtin", ""},
};
static constexpr int NUM_SPEAKERS = 5;

TFT_eSprite canvas(&M5.Lcd);

struct HubState {
  String timeStr   = "--:--";
  String dateStr   = "Syncing...";
  int temp         = 0;
  int tmin         = 0;
  int tmax         = 0;
  int hum          = 0;
  String cond      = "Wait";
  String icon      = "cloud";
  String mode      = "cn";     // "cn" | "en"
  String theme     = "cyber";
  String audio     = "hybrid";
  String target    = "living";
  bool scOnline    = false;
  int scBatt       = -1;
  String alert     = "";
  bool hubOk       = false;
  // ROG Eye Vision + Health + Music telemetry
  bool rogTrack    = false;
  int rogFaces     = 0;
  int rogSitMin    = 0;
  int rogSitLim    = 30;
  int rogTodayMin  = 0;
  bool rogTooClose = false;
  String rogMusic  = "off";
  int rogBass      = 0;
  int rogMid       = 0;
  int rogHigh      = 0;
  // Energy telemetry
  float pwrWatts   = 0.0f;
  float pwrKwh     = 0.0f;
  float pwrDayCny  = 0.0f;
  float pwrMonCny  = 0.0f;
  String pwrPeriod = "valley";
  float pwrPrice   = 0.288f;
  char pwrTopName[3][6] = {"", "", ""};
  int pwrTopW[3]   = {0, 0, 0};
  int pwrTopCount  = 0;
};

struct ClusterNode {
  char name[6] = "";
  bool up      = false;
  int cpu      = -1;
  int ram      = -1;
  char task[8] = "";
};

static constexpr int MAX_CLUSTER = 5;
ClusterNode clusterNodes[MAX_CLUSTER];
int clusterCount = 0;

RTC_DATA_ATTR int rtcSavedPage   = 0;
RTC_DATA_ATTR int rtcSavedBright = 0;

HubState hub;
int currentPage = 0; // 0=Dash, 1=Mode, 2=Theme, 3=Speaker, 4=RobotHead, 5=Cluster
int brightnessStep = 0;      // 0=68% (default), 1=52%, 2=36%, 3=off
int savedBrightnessStep = 0; // Remember last visible brightness across auto-sleep
bool screenSleeping = false;
bool autoDimmed = false;
unsigned long lastPollMs = 0;
unsigned long lastDrawMs = 0;
unsigned long lastInteractionMs = 0;
bool imuReady = false;
unsigned long sleepEnteredMs = 0;
unsigned long lastImuCheckMs = 0;
bool imuBaselineReady = false;
float restAx = 0.0f, restAy = 0.0f, restAz = 1.0f;
int tiltWakeHits = 0;
String lastAlertSeen = "";
int16_t pcmBuf[CHUNK_BYTES / 2];

static constexpr unsigned long DEEP_SLEEP_AFTER_MS = 180000UL; // 3 min in Stage-1 sleep on battery -> true ESP32 Deep Sleep!

// Top Hat Joystick state (official M5HatMiniJoyC driver for 0x54 + legacy 0x38 fallback)
M5HatMiniJoyC joyc;
JoyHatType joyType = JOY_NONE;
bool hatI2cActive = false;
int hatSdaPin = PIN_HAT_SDA;
int hatSclPin = PIN_HAT_SCL;
String joyScanInfo = "NO_HAT";
int joyX = 0;               // Landscape left(-100) .. right(+100)
int joyY = 0;               // Landscape down(-100) .. up(+100)
int joyZeroX = 2048;        // Auto-calibrated resting raw 12-bit ADC center X
int joyZeroY = 2048;        // Auto-calibrated resting raw 12-bit ADC center Y
int lastRawAdcX = -1;
int lastRawAdcY = -1;
int lastRawBtn = -1;
bool joyBtnDown = false;
bool joyBtnPrev = false;
unsigned long lastJoyNavMs = 0;
unsigned long lastJoyMoveMs = 0;
unsigned long lastJoyPollMs = 0;
int robotYaw = 0;           // StackChan yaw: -90..+90
int robotPitch = 25;        // StackChan pitch: 5..85 (25 = level gaze)
bool robotDirty = false;

static constexpr uint8_t BRIGHTNESS_LEVELS[3] = {68, 52, 36};
static constexpr unsigned long BATT_SLEEP_MS  = 25000UL; // Auto-sleep after 25s on battery
static constexpr unsigned long NIGHT_SLEEP_MS = 30000UL; // Auto-sleep after 30s at night (23:00-07:00) even on USB

// High-contrast vivid colors (RGB565) for crisp 1.14" IPS readability
static constexpr uint16_t C_BG       = 0x0000; // Pure black maximum contrast
static constexpr uint16_t C_CARD     = 0x10A3; // Clean dark navy card
static constexpr uint16_t C_BORDER   = 0x4A69; // Clear crisp border
static constexpr uint16_t C_TEXT     = 0xFFFF; // Pure bright white
static constexpr uint16_t C_MUTED    = 0xDF1F; // Bright ice-white (very readable!)
static constexpr uint16_t C_CYAN     = 0x07FF; // Vivid bright cyan
static constexpr uint16_t C_MINT     = 0x3FE9; // Vivid bright mint green
static constexpr uint16_t C_AMBER    = 0xFFE0; // Bright gold yellow
static constexpr uint16_t C_CORAL    = 0xF986; // Bright orange-red
static constexpr uint16_t C_PURPLE   = 0xC3FF; // Bright lavender

// ---------------------------------------------------------------------------
// Hardware Helpers
// ---------------------------------------------------------------------------

int getStickBatteryPct() {
  float v = M5.Axp.GetBatVoltage();
  int pct = (int)((v - 3.30f) / 0.85f * 100.0f);
  if (pct < 0) pct = 0;
  if (pct > 100) pct = 100;
  return pct;
}

bool isUsbPowered() {
  return M5.Axp.GetVBusVoltage() > 4.2f;
}

bool isNightTime() {
  if (hub.timeStr.length() < 2 || hub.timeStr[0] == '-') return false;
  int hr = hub.timeStr.substring(0, 2).toInt();
  return (hr >= 23 || hr < 7);
}

// ---------------------------------------------------------------------------
// Top Hat Joystick Driver (GPIO0 SDA / GPIO26 SCL, cleanly time-shared with PDM Mic)
// ---------------------------------------------------------------------------

void setJoyLed(uint8_t r, uint8_t g, uint8_t b) {
  if (!hatI2cActive) return;
  if (joyType == JOY_MINI) {
    uint32_t col = ((uint32_t)r << 16) | ((uint32_t)g << 8) | (uint32_t)b;
    joyc.setLEDColor(col);
  } else if (joyType == JOY_DUAL) {
    Wire.beginTransmission(0x38);
    Wire.write(0x20);
    Wire.write(r);
    Wire.write(g);
    Wire.write(b);
    Wire.endTransmission();
  }
}

bool probeI2cAddr(uint8_t addr) {
  Wire.beginTransmission(addr);
  return (Wire.endTransmission() == 0);
}

void recoverHatI2CBus() {
  // Standard I2C bus clear (NXP UM10204): releases battery-backed STM32F030F4 if stuck mid-byte
  // after esptool/I2S toggles GPIO0 (SDA).
  pinMode(PIN_HAT_SDA, INPUT_PULLUP);
  pinMode(PIN_HAT_SCL, OUTPUT_OPEN_DRAIN);
  digitalWrite(PIN_HAT_SCL, HIGH);
  delayMicroseconds(15);
  for (int i = 0; i < 16; i++) {
    digitalWrite(PIN_HAT_SCL, LOW);
    delayMicroseconds(15);
    digitalWrite(PIN_HAT_SCL, HIGH);
    delayMicroseconds(15);
    if (digitalRead(PIN_HAT_SDA) == HIGH && i >= 8) break;
  }
  // Emit explicit STOP condition: SDA LOW -> SCL HIGH -> SDA HIGH
  pinMode(PIN_HAT_SDA, OUTPUT_OPEN_DRAIN);
  digitalWrite(PIN_HAT_SDA, LOW);
  delayMicroseconds(15);
  digitalWrite(PIN_HAT_SCL, HIGH);
  delayMicroseconds(15);
  digitalWrite(PIN_HAT_SDA, HIGH);
  delayMicroseconds(15);
  pinMode(PIN_HAT_SDA, INPUT_PULLUP);
  pinMode(PIN_HAT_SCL, INPUT_PULLUP);
  delay(5);
}

void initHatI2C(bool detectModel = false) {
  if (!hatI2cActive) {
    recoverHatI2CBus();
    Wire.begin(PIN_HAT_SDA, PIN_HAT_SCL, 100000UL);
    Wire.setTimeOut(20);
    hatI2cActive = true;
    delay(20);
  }
  if (!detectModel) {
    if (joyType == JOY_MINI) {
      joyc.begin(&Wire, MiniJoyC_ADDR, PIN_HAT_SDA, PIN_HAT_SCL, 100000UL);
    }
    return;
  }

  joyType = JOY_NONE;
  joyScanInfo = "NO_HAT";

  // 1. Official M5Stack MiniJoyC Hat driver (uses exact 2-byte single-axis reads at 0x00/0x02!)
  if (joyc.begin(&Wire, MiniJoyC_ADDR, PIN_HAT_SDA, PIN_HAT_SCL, 100000UL)) {
    joyType = JOY_MINI;
    joyScanInfo = "MINI_JOYC";
    joyc.setLEDColor(0x000000); // Turn off LED completely
    delay(5);
    int cx = (int)joyc.getADCValue(ADC_X);
    int cy = (int)joyc.getADCValue(ADC_Y);
    if (cx > 500 && cx < 3600) joyZeroX = cx;
    if (cy > 500 && cy < 3600) joyZeroY = cy;
    lastRawAdcX = cx;
    lastRawAdcY = cy;
    lastRawBtn = joyc.getButtonStatus() ? 1 : 0;
    return;
  }

  Wire.beginTransmission(0x54);
  uint8_t err54 = Wire.endTransmission(true);

  // 2. Legacy JoyC / HAT-Joystick (0x38)
  Wire.beginTransmission(0x38);
  if (Wire.endTransmission(true) == 0) {
    Wire.beginTransmission(0x38);
    Wire.write(0x60);
    if (Wire.endTransmission(true) == 0 && Wire.requestFrom((uint8_t)0x38, (uint8_t)4) == 4) {
      uint8_t b0 = Wire.read(), b1 = Wire.read(), b2 = Wire.read(), b3 = Wire.read();
      if (b0 >= 55 && b0 <= 145 && b1 >= 55 && b1 <= 145 && b2 >= 55 && b2 <= 145 && b3 >= 55 && b3 <= 145) {
        joyType = JOY_DUAL;
        joyScanInfo = "DUAL_JOYC";
        setJoyLed(0, 0, 0);
        return;
      }
    }
    joyType = JOY_HAT;
    joyScanInfo = "JOY_HAT";
    return;
  }

  Wire.end();
  hatI2cActive = false;
  pinMode(PIN_HAT_SDA, INPUT_PULLUP);
  pinMode(PIN_HAT_SCL, INPUT_PULLUP);
  delayMicroseconds(50);
  int sdaLvl = digitalRead(PIN_HAT_SDA);
  int sclLvl = digitalRead(PIN_HAT_SCL);
  char diag[24];
  snprintf(diag, sizeof(diag), "NOHAT_E%u_%d%d", (unsigned)err54, sdaLvl, sclLvl);
  joyScanInfo = diag;
}

void releaseHatI2C() {
  if (!hatI2cActive) return;
  Wire.end();
  hatI2cActive = false;
}

const char* joyTypeName() {
  if (joyType == JOY_MINI) return "MINI JOYC";
  if (joyType == JOY_DUAL) return "DUAL JOYC";
  if (joyType == JOY_HAT)  return "JOY HAT";
  return joyScanInfo.c_str();
}

bool readJoystick() {
  if (!hatI2cActive || joyType == JOY_NONE) return false;
  int rawX = 0, rawY = 0;
  bool pressed = false;

  if (joyType == JOY_MINI) {
    // Official M5HatMiniJoyC single-axis reads (0x00=2B ADC_X, 0x02=2B ADC_Y, 0x30=1B BTN where 0=pressed)
    int ax = (int)joyc.getADCValue(ADC_X);
    int ay = (int)joyc.getADCValue(ADC_Y);
    bool btnHigh = joyc.getButtonStatus();
    if (ax == 0 && ay == 0) return false;
    lastRawAdcX = ax;
    lastRawAdcY = ay;
    lastRawBtn = btnHigh ? 1 : 0;
    pressed = !btnHigh; // Official Calibration.ino line 293: `if (!joyc.getButtonStatus())` = pressed!

    int dx = ax - joyZeroX;
    int dy = ay - joyZeroY;
    rawX = constrain(-dy / 14, -100, 100);
    rawY = constrain(dx / 14, -100, 100);
  } else if (joyType == JOY_HAT) {
    // HAT-Joystick (0x38): 0x02 = int8 X (-127..127), int8 Y (-127..127), btn (0=pressed, 1=released)
    Wire.beginTransmission(0x38);
    Wire.write(0x02);
    if (Wire.endTransmission(false) != 0 || Wire.requestFrom((uint8_t)0x38, (uint8_t)3) != 3) return false;
    int8_t sx = (int8_t)Wire.read();
    int8_t sy = (int8_t)Wire.read();
    uint8_t sb = Wire.read();
    pressed = (sb == 0);
    rawX = constrain((int)(-sy * 100 / 115), -100, 100);
    rawY = constrain((int)(sx * 100 / 115), -100, 100);
  } else if (joyType == JOY_DUAL) {
    // Dual JoyC (0x38): 0x60 = 4 bytes (lx, ly, rx, ry in 0..200, center 100); 0x64 = bit0 R-btn, bit1 L-btn
    Wire.beginTransmission(0x38);
    Wire.write(0x60);
    if (Wire.endTransmission(false) != 0 || Wire.requestFrom((uint8_t)0x38, (uint8_t)4) != 4) return false;
    int lx = (int)Wire.read() - 100;
    int ly = (int)Wire.read() - 100;
    (void)Wire.read();
    (void)Wire.read();
    Wire.beginTransmission(0x38);
    Wire.write(0x64);
    if (Wire.endTransmission(false) == 0 && Wire.requestFrom((uint8_t)0x38, (uint8_t)1) == 1) {
      uint8_t b = Wire.read();
      pressed = ((b & 0x03) != 0);
    }
    rawX = constrain(lx, -100, 100);
    rawY = constrain(ly, -100, 100);
  }

  joyX = (abs(rawX) < 35) ? 0 : rawX;
  joyY = (abs(rawY) < 35) ? 0 : rawY;
  joyBtnDown = pressed;
  return true;
}

void enterSleep() {
  if (screenSleeping) return;
  screenSleeping = true;
  sleepEnteredMs = millis();
  lastImuCheckMs = sleepEnteredMs;
  imuBaselineReady = false;
  tiltWakeHits = 0;
  setJoyLed(0, 0, 0);           // Turn off Hat LED in sleep
  releaseHatI2C();              // Release Hat I2C bus to save pull-up current
  M5.Axp.SetLDO2(false);        // Cut TFT backlight completely
  M5.Lcd.writecommand(0x10);    // ST7789 SLPIN (panel controller sleep)
  WiFi.setSleep(true);          // ESP32 Wi-Fi Modem-Sleep (keep CPU freq stable so Wi-Fi never drops!)
}

void enterDeepSleep() {
  // Stage-2 True Hardware Deep Sleep (~2 mA -> multi-day battery life!):
  // Strictly battery-only; never fires while USB-powered or while M5 button is held.
  if (isUsbPowered() || digitalRead(BUTTON_A_PIN) == LOW) return;

  rtcSavedPage = currentPage;
  rtcSavedBright = savedBrightnessStep;

  setJoyLed(0, 0, 0);
  releaseHatI2C();

  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
  delay(25);

  M5.Lcd.writecommand(0x10); // ST7789 SLPIN
  M5.Axp.SetSleep();         // Cuts LDO2, LDO3, EXTEN 5V, Mic LDO; keeps ONLY DCDC1 3.3V!
  delay(15);

  esp_sleep_disable_wakeup_source(ESP_SLEEP_WAKEUP_ALL);
  esp_sleep_enable_ext0_wakeup(GPIO_NUM_37, 0); // Front M5 Button A (GPIO37 = RTC_GPIO1, active-LOW)
  esp_deep_sleep_start();
}

bool checkImuPickupWake() {
  if (!imuReady) return false;
  unsigned long now = millis();
  // 1.2s settle grace after entering sleep so putting it down won't immediately re-wake
  if ((now - sleepEnteredMs) < 1200UL) return false;
  if ((now - lastImuCheckMs) < 120UL) return false;
  lastImuCheckMs = now;

  float ax = 0.0f, ay = 0.0f, az = 0.0f;
  float gx = 0.0f, gy = 0.0f, gz = 0.0f;
  M5.Imu.getAccelData(&ax, &ay, &az);
  M5.Imu.getGyroData(&gx, &gy, &gz);

  if (!imuBaselineReady) {
    restAx = ax;
    restAy = ay;
    restAz = az;
    imuBaselineReady = true;
    return false;
  }

  float gyroMag = sqrtf(gx * gx + gy * gy + gz * gz);
  float dx = ax - restAx;
  float dy = ay - restAy;
  float dz = az - restAz;
  float dA = sqrtf(dx * dx + dy * dy + dz * dz);

  // Fast pickup / wrist turn (ignores single desk knocks without real rotation)
  if (gyroMag > 90.0f && dA > 0.22f) {
    return true;
  }
  // Gentle lift / angle change held for ~240ms
  if (dA > 0.42f) {
    tiltWakeHits++;
    if (tiltWakeHits >= 2) return true;
  } else {
    tiltWakeHits = 0;
    if (gyroMag < 15.0f && dA < 0.08f) {
      // Gently adapt resting baseline to eliminate slow sensor drift
      restAx = restAx * 0.92f + ax * 0.08f;
      restAy = restAy * 0.92f + ay * 0.08f;
      restAz = restAz * 0.92f + az * 0.08f;
    }
  }
  return false;
}

void wakeScreen() {
  if (!screenSleeping) return;
  WiFi.setSleep(false);
  if (WiFi.status() != WL_CONNECTED) {
    WiFi.reconnect();
  }
  M5.Lcd.writecommand(0x11);    // ST7789 SLPOUT
  delay(20);
  M5.Axp.SetLDO2(true);
  screenSleeping = false;
  autoDimmed = false;
  brightnessStep = savedBrightnessStep;
  M5.Axp.ScreenBreath(BRIGHTNESS_LEVELS[brightnessStep]);
  if (joyType != JOY_NONE) {
    initHatI2C(false);
    setJoyLed(0, 0, 0);
  }
  lastInteractionMs = millis();
}

void applyBrightness() {
  if (brightnessStep == 3) {
    enterSleep();
    return;
  }
  savedBrightnessStep = brightnessStep;
  if (screenSleeping) {
    wakeScreen();
    return;
  }
  autoDimmed = false;
  M5.Axp.ScreenBreath(BRIGHTNESS_LEVELS[brightnessStep]);
}

void beepTone(int freq, int ms) {
  // Piezo buzzer on M5StickC Plus is fixed 50% duty square wave (shrill); keep silent!
  (void)freq;
  (void)ms;
}

void initMicI2S() {
  i2s_config_t cfg = {
      .mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX | I2S_MODE_PDM),
      .sample_rate = I2S_RATE,
      .bits_per_sample = I2S_BITS_PER_SAMPLE_16BIT,
      .channel_format = I2S_CHANNEL_FMT_ONLY_RIGHT,
      .communication_format = I2S_COMM_FORMAT_STAND_I2S,
      .intr_alloc_flags = ESP_INTR_FLAG_LEVEL1,
      .dma_buf_count = 8,
      .dma_buf_len = 512,
      .use_apll = false,
      .tx_desc_auto_clear = false,
      .fixed_mclk = 0,
  };
  i2s_pin_config_t pins = {
      .mck_io_num = I2S_PIN_NO_CHANGE,
      .bck_io_num = I2S_PIN_NO_CHANGE,
      .ws_io_num = PIN_MIC_CLK,
      .data_out_num = I2S_PIN_NO_CHANGE,
      .data_in_num = PIN_MIC_DATA,
  };
  i2s_driver_install(I2S_NUM_0, &cfg, 0, nullptr);
  i2s_set_pin(I2S_NUM_0, &pins);
  i2s_set_clk(I2S_NUM_0, I2S_RATE, I2S_BITS_PER_SAMPLE_16BIT, I2S_CHANNEL_MONO);
}

void stopMicI2S() {
  i2s_driver_uninstall(I2S_NUM_0);
}

// ---------------------------------------------------------------------------
// Drawing Helpers
// ---------------------------------------------------------------------------

void drawWeatherIcon(int cx, int cy, const String& icon) {
  if (icon == "sun") {
    canvas.fillCircle(cx, cy, 10, C_AMBER);
    for (int i = 0; i < 8; i++) {
      float a = i * 0.785398f;
      int x0 = cx + (int)(cosf(a) * 13);
      int y0 = cy + (int)(sinf(a) * 13);
      int x1 = cx + (int)(cosf(a) * 17);
      int y1 = cy + (int)(sinf(a) * 17);
      canvas.drawLine(x0, y0, x1, y1, C_AMBER);
    }
  } else if (icon == "rain" || icon == "storm") {
    canvas.fillCircle(cx - 8, cy - 3, 7, C_MUTED);
    canvas.fillCircle(cx + 2, cy - 6, 9, C_TEXT);
    canvas.fillCircle(cx + 10, cy - 2, 6, C_MUTED);
    canvas.fillRoundRect(cx - 14, cy - 3, 30, 9, 4, C_TEXT);
    if (icon == "storm") {
      canvas.drawLine(cx, cy + 7, cx - 4, cy + 13, C_AMBER);
      canvas.drawLine(cx - 4, cy + 13, cx + 2, cy + 13, C_AMBER);
      canvas.drawLine(cx + 2, cy + 13, cx - 2, cy + 19, C_AMBER);
    } else {
      canvas.drawLine(cx - 8, cy + 9, cx - 10, cy + 16, C_CYAN);
      canvas.drawLine(cx, cy + 9, cx - 2, cy + 16, C_CYAN);
      canvas.drawLine(cx + 8, cy + 9, cx + 6, cy + 16, C_CYAN);
    }
  } else {
    canvas.fillCircle(cx - 8, cy, 7, C_MUTED);
    canvas.fillCircle(cx + 2, cy - 4, 9, C_TEXT);
    canvas.fillCircle(cx + 10, cy + 1, 6, C_MUTED);
    canvas.fillRoundRect(cx - 14, cy, 30, 9, 4, C_TEXT);
  }
}

void drawTopBar() {
  canvas.fillRect(0, 0, 240, 22, 0x1082);
  // Wi-Fi status dot
  uint16_t wifiCol = (WiFi.status() == WL_CONNECTED && hub.hubOk) ? C_MINT : C_CORAL;
  canvas.fillCircle(8, 11, 4, wifiCol);

  // Mode badge (Font 2 readable!)
  bool isEn = (hub.mode == "en");
  uint16_t pillCol = isEn ? C_MINT : C_CYAN;
  canvas.fillRoundRect(16, 2, 34, 18, 4, pillCol);
  canvas.setTextColor(C_BG, pillCol);
  canvas.setTextDatum(MC_DATUM);
  canvas.drawString(isEn ? "EN" : "CN", 33, 12, 2);

  // Active theme tag (Font 2 bright gold!)
  String tUpper = hub.theme;
  tUpper.toUpperCase();
  canvas.setTextColor(C_AMBER, 0x1082);
  canvas.setTextDatum(ML_DATUM);
  canvas.drawString(tUpper, 56, 12, 2);

  // Right: StackChan + StickC battery (Font 2 crisp white!)
  char battBuf[24];
  int sb = getStickBatteryPct();
  const char* chg = isUsbPowered() ? "+" : "";
  if (hub.scOnline && hub.scBatt >= 0) {
    snprintf(battBuf, sizeof(battBuf), "S%d %s%d%%", hub.scBatt, chg, sb);
  } else {
    snprintf(battBuf, sizeof(battBuf), "%s%d%%", chg, sb);
  }
  canvas.setTextColor(C_TEXT, 0x1082);
  canvas.setTextDatum(MR_DATUM);
  canvas.drawString(battBuf, 236, 12, 2);
  canvas.drawFastHLine(0, 22, 240, C_BORDER);
}

void drawBottomBar(const char* leftTxt, const char* rightTxt, uint16_t bgCol = 0x10A3) {
  canvas.fillRect(0, 113, 240, 22, bgCol);
  canvas.drawFastHLine(0, 113, 240, C_BORDER);
  uint16_t lCol = (bgCol == C_AMBER || bgCol == C_MINT) ? C_BG : C_TEXT;
  uint16_t rCol = (bgCol == C_AMBER || bgCol == C_MINT) ? C_BG : C_CYAN;
  canvas.setTextColor(lCol, bgCol);
  canvas.setTextDatum(ML_DATUM);
  canvas.drawString(leftTxt, 6, 125, 2);
  canvas.setTextDatum(MR_DATUM);
  canvas.setTextColor(rCol, bgCol);
  canvas.drawString(rightTxt, 234, 125, 2);
}

void drawDashboard() {
  canvas.fillSprite(C_BG);
  drawTopBar();

  // Left: Giant crisp Clock + bold Date (Font 2)
  canvas.setTextDatum(TL_DATUM);
  canvas.setTextColor(C_TEXT, C_BG);
  canvas.drawString(hub.timeStr, 6, 30, 6);

  canvas.setTextColor(C_MUTED, C_BG);
  canvas.drawString(hub.dateStr, 8, 86, 2);

  // Right: High-contrast Ningbo Weather Card
  canvas.fillRoundRect(140, 27, 96, 81, 8, C_CARD);
  canvas.drawRoundRect(140, 27, 96, 81, 8, C_BORDER);
  drawWeatherIcon(164, 49, hub.icon);

  canvas.setTextDatum(MR_DATUM);
  canvas.setTextColor(C_TEXT, C_CARD);
  char tmpBuf[12];
  snprintf(tmpBuf, sizeof(tmpBuf), "%dC", hub.temp);
  canvas.drawString(tmpBuf, 232, 50, 4);

  canvas.setTextDatum(MC_DATUM);
  canvas.setTextColor(C_CYAN, C_CARD);
  canvas.drawString(hub.cond, 188, 76, 2);

  char rngBuf[16];
  snprintf(rngBuf, sizeof(rngBuf), "%d~%dC", hub.tmin, hub.tmax);
  canvas.setTextColor(C_AMBER, C_CARD);
  canvas.drawString(rngBuf, 188, 95, 2);

  if (hub.alert.length() > 0) {
    uint16_t aCol = (hub.alert == "error") ? C_CORAL : ((hub.alert == "morning") ? C_AMBER : C_MINT);
    String msg = "NEW: " + hub.alert;
    msg.toUpperCase();
    drawBottomBar(msg.c_str(), "M5:Talk", aCol);
  } else {
    drawBottomBar("HOLD M5:Talk", "B:Menu");
  }
  canvas.pushSprite(0, 0);
}

void drawModePage() {
  canvas.fillSprite(C_BG);
  drawTopBar();

  bool isEn = (hub.mode == "en");
  uint16_t accent = isEn ? C_MINT : C_CYAN;
  canvas.fillRoundRect(8, 28, 224, 80, 10, C_CARD);
  canvas.drawRoundRect(8, 28, 224, 80, 10, accent);

  canvas.setTextDatum(MC_DATUM);
  canvas.setTextColor(C_MUTED, C_CARD);
  canvas.drawString("VOICE MODE", 120, 42, 2);

  canvas.setTextColor(accent, C_CARD);
  canvas.drawString(isEn ? "GRADE-4 EN" : "CHINESE", 120, 69, 4);

  canvas.setTextColor(C_TEXT, C_CARD);
  canvas.drawString(isEn ? "US -> HomePod" : "Tap M5 -> EN", 120, 95, 2);

  drawBottomBar("TAP M5:Swap", "B:Theme");
  canvas.pushSprite(0, 0);
}

void drawThemePage() {
  canvas.fillSprite(C_BG);
  drawTopBar();

  uint16_t accent = C_CYAN;
  if (hub.theme == "cat") accent = C_AMBER;
  else if (hub.theme == "cyber") accent = C_MINT;
  else if (hub.theme == "pixel") accent = C_PURPLE;
  else if (hub.theme == "cream") accent = C_CORAL;

  canvas.fillRoundRect(8, 28, 224, 80, 10, C_CARD);
  canvas.drawRoundRect(8, 28, 224, 80, 10, accent);

  canvas.setTextDatum(MC_DATUM);
  canvas.setTextColor(C_MUTED, C_CARD);
  canvas.drawString("AVATAR FACE", 120, 42, 2);

  String up = hub.theme;
  up.toUpperCase();
  canvas.setTextColor(accent, C_CARD);
  canvas.drawString(up, 120, 69, 4);

  // 5 dots indicator
  for (int i = 0; i < NUM_THEMES; i++) {
    int dx = 92 + i * 14;
    bool active = (hub.theme == THEMES[i]);
    if (active) canvas.fillCircle(dx, 95, 5, accent);
    else canvas.drawCircle(dx, 95, 3, C_TEXT);
  }

  drawBottomBar("TAP M5:Next", "B:Speaker");
  canvas.pushSprite(0, 0);
}

int currentSpeakerIndex() {
  if (hub.audio == "builtin") return 4;
  if (hub.target == "living2") return 1;
  if (hub.target == "bedroom") return 2;
  if (hub.target == "bedroom2") return 3;
  return 0;
}

void drawSpeakerPage() {
  canvas.fillSprite(C_BG);
  drawTopBar();

  int idx = currentSpeakerIndex();
  const SpeakerOpt& sp = SPEAKERS[idx];
  uint16_t accent = (idx == 4) ? C_AMBER : ((idx >= 2) ? C_PURPLE : C_MINT);

  canvas.fillRoundRect(8, 28, 224, 80, 10, C_CARD);
  canvas.drawRoundRect(8, 28, 224, 80, 10, accent);

  canvas.setTextDatum(MC_DATUM);
  canvas.setTextColor(C_MUTED, C_CARD);
  canvas.drawString("SPEAKER OUT", 120, 42, 2);

  canvas.setTextColor(accent, C_CARD);
  canvas.drawString(sp.label, 120, 68, 4);

  for (int i = 0; i < NUM_SPEAKERS; i++) {
    int dx = 92 + i * 14;
    if (i == idx) canvas.fillCircle(dx, 95, 5, accent);
    else canvas.drawCircle(dx, 95, 3, C_TEXT);
  }

  drawBottomBar("TAP M5:Next", "B:Robot");
  canvas.pushSprite(0, 0);
}

void drawRobotPage() {
  canvas.fillSprite(C_BG);
  drawTopBar();

  // Left: Live Gimbal Radar (YAW -90..90, PITCH 5..85)
  canvas.fillRoundRect(8, 28, 108, 80, 10, C_CARD);
  canvas.drawRoundRect(8, 28, 108, 80, 10, C_CYAN);
  int cx = 62, cy = 68;
  canvas.drawFastHLine(20, cy, 84, C_BORDER);
  canvas.drawFastVLine(cx, 36, 64, C_BORDER);
  canvas.drawCircle(cx, cy, 24, C_BORDER);
  int dotX = cx + map(constrain(robotYaw, -90, 90), -90, 90, 38, -38);
  int dotY = cy - map(constrain(robotPitch, 5, 85), 5, 85, -26, 26);
  canvas.fillCircle(dotX, dotY, 6, C_MINT);
  canvas.drawCircle(dotX, dotY, 8, C_CYAN);

  // Right: Angles + Hat Status
  canvas.fillRoundRect(122, 28, 110, 80, 10, C_CARD);
  canvas.drawRoundRect(122, 28, 110, 80, 10, C_BORDER);
  canvas.setTextDatum(MC_DATUM);
  canvas.setTextColor(C_CYAN, C_CARD);
  canvas.drawString("ROBOT HEAD", 177, 41, 2);

  char buf[24];
  snprintf(buf, sizeof(buf), "Y:%+d P:%d", robotYaw, robotPitch);
  canvas.setTextColor(C_TEXT, C_CARD);
  canvas.drawString(buf, 177, 65, 2);

  canvas.setTextColor((joyType != JOY_NONE) ? C_MINT : C_AMBER, C_CARD);
  canvas.drawString(joyTypeName(), 177, 92, 2);

  drawBottomBar("M5:Look / Joy:Aim", "B:Sys");
  canvas.pushSprite(0, 0);
}

void drawClusterPage() {
  canvas.fillSprite(C_BG);
  drawTopBar();

  if (clusterCount <= 0) {
    canvas.setTextDatum(MC_DATUM);
    canvas.setTextColor(C_MUTED, C_BG);
    canvas.drawString("Syncing Homelab...", 120, 68, 2);
    drawBottomBar("TAP M5:Refresh", "B:Home");
    canvas.pushSprite(0, 0);
    return;
  }

  for (int i = 0; i < clusterCount && i < MAX_CLUSTER; i++) {
    const ClusterNode& nd = clusterNodes[i];
    int y = 25 + i * 18;
    int cy = y + 8;

    // Subtle alternating row stripe
    if (i % 2 == 1) {
      canvas.fillRect(0, y, 240, 18, 0x0842);
    }

    // Status dot
    canvas.fillCircle(8, cy, 4, nd.up ? C_MINT : C_CORAL);

    // Host short name (M4 / M5 / M2 / UBU / NAS)
    canvas.setTextDatum(ML_DATUM);
    canvas.setTextColor(nd.up ? C_TEXT : C_CORAL, (i % 2 == 1) ? 0x0842 : C_BG);
    canvas.drawString(nd.name, 16, cy, 2);

    if (nd.up && nd.cpu >= 0) {
      // Compact CPU progress bar (32px wide)
      int barW = constrain(nd.cpu * 32 / 100, 1, 32);
      uint16_t barCol = (nd.cpu >= 80) ? C_CORAL : ((nd.cpu >= 45) ? C_AMBER : C_MINT);
      canvas.fillRect(52, cy - 4, 32, 8, 0x2104);
      canvas.fillRect(52, cy - 4, barW, 8, barCol);

      char cbuf[16];
      snprintf(cbuf, sizeof(cbuf), "C%2d", nd.cpu);
      canvas.setTextColor(barCol, (i % 2 == 1) ? 0x0842 : C_BG);
      canvas.drawString(cbuf, 88, cy, 2);

      char rbuf[16];
      snprintf(rbuf, sizeof(rbuf), "R%2d", nd.ram);
      uint16_t ramCol = (nd.ram >= 85) ? C_CORAL : ((nd.ram >= 70) ? C_AMBER : C_CYAN);
      canvas.setTextColor(ramCol, (i % 2 == 1) ? 0x0842 : C_BG);
      canvas.drawString(rbuf, 130, cy, 2);

      // Right-aligned live task badge
      canvas.setTextDatum(MR_DATUM);
      bool activeTask = (strcmp(nd.task, "IDLE") != 0 && strlen(nd.task) > 0);
      canvas.setTextColor(activeTask ? C_AMBER : C_MUTED, (i % 2 == 1) ? 0x0842 : C_BG);
      canvas.drawString(nd.task, 236, cy, 2);
    } else if (nd.up) {
      canvas.setTextColor(C_MINT, (i % 2 == 1) ? 0x0842 : C_BG);
      canvas.drawString("ONLINE", 52, cy, 2);
      canvas.setTextDatum(MR_DATUM);
      canvas.setTextColor(C_CYAN, (i % 2 == 1) ? 0x0842 : C_BG);
      canvas.drawString(nd.task, 236, cy, 2);
    } else {
      canvas.setTextColor(C_CORAL, (i % 2 == 1) ? 0x0842 : C_BG);
      canvas.drawString("OFFLINE", 52, cy, 2);
    }
  }

  drawBottomBar("TAP M5:Refresh", "B:Next");
  canvas.pushSprite(0, 0);
}

void drawRogPage() {
  canvas.fillSprite(C_BG);
  drawTopBar();

  // Row 1 (y: 26..48): Face Tracking badge + Posture distance badge
  uint16_t trkCol = hub.rogTrack ? C_MINT : C_MUTED;
  canvas.fillRoundRect(6, 26, 108, 22, 5, hub.rogTrack ? 0x0262 : 0x18E3);
  canvas.drawRoundRect(6, 26, 108, 22, 5, trkCol);
  canvas.fillCircle(17, 37, 4, (hub.rogTrack && hub.rogFaces > 0) ? C_MINT : (hub.rogTrack ? C_AMBER : C_MUTED));
  canvas.setTextDatum(ML_DATUM);
  canvas.setTextColor(trkCol, hub.rogTrack ? 0x0262 : 0x18E3);
  canvas.drawString(hub.rogTrack ? (hub.rogFaces > 0 ? "TRACK:LOCK" : "TRACK:ON") : "TRACK:OFF", 26, 38, 2);

  uint16_t distBg  = hub.rogTooClose ? 0x6000 : 0x10A3;
  uint16_t distCol = hub.rogTooClose ? C_CORAL : (hub.rogTrack ? C_CYAN : C_MUTED);
  canvas.fillRoundRect(122, 26, 112, 22, 5, distBg);
  canvas.drawRoundRect(122, 26, 112, 22, 5, distCol);
  canvas.setTextDatum(MC_DATUM);
  canvas.setTextColor(distCol, distBg);
  canvas.drawString(hub.rogTooClose ? "TOO CLOSE!" : "DIST: OK", 178, 38, 2);

  // Row 2 (y: 53..79): Sedentary progress bar
  int lim = max(1, hub.rogSitLim);
  int pct = constrain(hub.rogSitMin * 100 / lim, 0, 100);
  uint16_t sitCol = (pct >= 100) ? C_CORAL : ((pct >= 75) ? C_AMBER : C_MINT);
  char sitBuf[24];
  snprintf(sitBuf, sizeof(sitBuf), "SIT %d/%dm", hub.rogSitMin, lim);
  canvas.setTextDatum(ML_DATUM);
  canvas.setTextColor(sitCol, C_BG);
  canvas.drawString(sitBuf, 8, 60, 2);

  char todBuf[20];
  snprintf(todBuf, sizeof(todBuf), "TODAY %dm", hub.rogTodayMin);
  canvas.setTextDatum(MR_DATUM);
  canvas.setTextColor(C_MUTED, C_BG);
  canvas.drawString(todBuf, 232, 60, 2);

  canvas.fillRoundRect(8, 70, 224, 9, 3, 0x2104);
  int barW = constrain(224 * pct / 100, (pct > 0 ? 4 : 0), 224);
  if (barW > 0) {
    canvas.fillRoundRect(8, 70, barW, 9, 3, sitCol);
  }

  // Row 3 (y: 84..108): Music Beat Light mode + 3-band mini spectrum
  String mUp = hub.rogMusic;
  mUp.toUpperCase();
  bool mOn = (hub.rogMusic != "off" && hub.rogMusic.length() > 0);
  uint16_t mCol = C_MUTED;
  if (hub.rogMusic == "neon") mCol = C_CYAN;
  else if (hub.rogMusic == "cyber") mCol = 0xF81F; // magenta
  else if (hub.rogMusic == "vu") mCol = C_MINT;
  else if (hub.rogMusic == "warm") mCol = C_AMBER;

  canvas.fillRoundRect(8, 84, 130, 23, 5, mOn ? 0x10A3 : 0x18E3);
  canvas.drawRoundRect(8, 84, 130, 23, 5, mCol);
  canvas.setTextDatum(ML_DATUM);
  canvas.setTextColor(mCol, mOn ? 0x10A3 : 0x18E3);
  String mLabel = "MUSIC: " + mUp;
  canvas.drawString(mLabel, 16, 96, 2);

  // Mini 3-band Bass / Mid / High bars (x: 148..232)
  const int vals[3] = {hub.rogBass, hub.rogMid, hub.rogHigh};
  const uint16_t cols[3] = {C_CORAL, C_CYAN, C_AMBER};
  const char* tags[3] = {"B", "M", "H"};
  for (int i = 0; i < 3; i++) {
    int bx = 148 + i * 28;
    int h = mOn ? map(constrain(vals[i], 0, 100), 0, 100, 3, 18) : 2;
    canvas.fillRect(bx, 85, 12, 18, 0x2104);
    canvas.fillRect(bx, 103 - h, 12, h, mOn ? cols[i] : C_MUTED);
    canvas.setTextDatum(ML_DATUM);
    canvas.setTextColor(C_MUTED, C_BG);
    canvas.drawString(tags[i], bx + 14, 96, 1);
  }

  drawBottomBar("TAP:Music", "HOLD:Track");
  canvas.pushSprite(0, 0);
}

// ---------------------------------------------------------------------------
// Page 7: Cyber Aquarium (Interactive 30 FPS Fish Tank + Joystick Net + Liquid Physics)
// ---------------------------------------------------------------------------

struct CyberFish {
  float x, y;
  float vx, vy;
  float baseSpeed;
  int size;
  uint16_t bodyCol;
  uint16_t finCol;
  uint16_t stripeCol;
  float phase;
  unsigned long happyUntil;
  unsigned long immuneUntil;
};

struct Bubble {
  float x, y;
  float vy;
  int r;
  bool active;
};

struct FoodPellet {
  float x, y;
  float vy;
  float phase;
  bool active;
};

static constexpr int NUM_FISH = 5;
static constexpr int NUM_BUBBLES = 18;
static constexpr int NUM_FOOD = 10;

CyberFish aqFish[NUM_FISH];
Bubble aqBubbles[NUM_BUBBLES];
FoodPellet aqFood[NUM_FOOD];
bool aqInited = false;
unsigned long lastAqFrameMs = 0;
unsigned long aqEnteredMs = 0;
unsigned long aqScaredUntil = 0;
float aqTiltX = 0.0f;       // Smoothed left/right tilt (-1..1)
float aqPrevTiltX = 0.0f;
float aqWaveAmp = 1.8f;     // Dynamic wave slosh amplitude (1.8 calm .. 9.0 splash)
float aqPrevMag = 1.0f;
int aqFeedCount = 0;

// Cyber Fishing Net (controlled by MiniJoyC joystick)
float netX = 120.0f;
float netY = 64.0f;
bool netActive = false;
unsigned long netLastMoveMs = 0;
int caughtFishIdx = -1;
unsigned long caughtUntilMs = 0;
int aqCatchCount = 0;
bool aqJoyBtnPrev = false;

float aqWaterSurfaceY(int x, float t) {
  float tiltSlope = aqTiltX * (float)(x - 120) * 0.22f;
  float wave = sinf(t * 4.2f + x * 0.065f) * aqWaveAmp
             + cosf(t * 2.7f - x * 0.04f) * (aqWaveAmp * 0.4f);
  return constrain(20.0f + tiltSlope + wave, 4.0f, 52.0f);
}

void initAquarium() {
  if (aqInited) return;
  aqInited = true;
  const uint16_t bodies[NUM_FISH]  = {C_CYAN,  C_CORAL, C_AMBER, 0xF81F, C_MINT};
  const uint16_t fins[NUM_FISH]    = {0x04DF,  C_TEXT,  0xFBE0,  C_CYAN, 0x07E8};
  const uint16_t stripes[NUM_FISH] = {C_TEXT,  C_TEXT,  C_CORAL, C_AMBER, C_CYAN};
  const int sizes[NUM_FISH]        = {11, 9, 10, 8, 9};
  const float speeds[NUM_FISH]     = {1.25f, 1.05f, 0.90f, 1.45f, 1.15f};
  for (int i = 0; i < NUM_FISH; i++) {
    aqFish[i].x = 35.0f + i * 42.0f;
    aqFish[i].y = 42.0f + (i % 3) * 22.0f;
    aqFish[i].baseSpeed = speeds[i];
    aqFish[i].vx = (i % 2 == 0) ? speeds[i] : -speeds[i];
    aqFish[i].vy = 0.0f;
    aqFish[i].size = sizes[i];
    aqFish[i].bodyCol = bodies[i];
    aqFish[i].finCol = fins[i];
    aqFish[i].stripeCol = stripes[i];
    aqFish[i].phase = i * 1.3f;
    aqFish[i].happyUntil = 0;
    aqFish[i].immuneUntil = 0;
  }
  for (int i = 0; i < NUM_BUBBLES; i++) {
    aqBubbles[i].x = (float)random(12, 228);
    aqBubbles[i].y = (float)random(28, 118);
    aqBubbles[i].vy = 0.65f + (random(0, 10) * 0.09f);
    aqBubbles[i].r = (i % 3 == 0) ? 2 : 1;
    aqBubbles[i].active = true;
  }
  for (int i = 0; i < NUM_FOOD; i++) {
    aqFood[i].active = false;
  }
}

void spawnBubbleAt(float x, float y, int r = 2) {
  for (int i = 0; i < NUM_BUBBLES; i++) {
    if (!aqBubbles[i].active || aqBubbles[i].y < 24.0f) {
      aqBubbles[i].x = constrain(x, 6.0f, 234.0f);
      aqBubbles[i].y = constrain(y, 24.0f, 116.0f);
      aqBubbles[i].vy = 1.0f + (random(0, 8) * 0.1f);
      aqBubbles[i].r = r;
      aqBubbles[i].active = true;
      return;
    }
  }
}

void dropFishFood() {
  initAquarium();
  float t = millis() / 1000.0f;
  int dropped = 0;
  for (int i = 0; i < NUM_FOOD && dropped < 5; i++) {
    if (!aqFood[i].active) {
      int fx = 42 + random(0, 156);
      aqFood[i].x = (float)fx;
      aqFood[i].y = aqWaterSurfaceY(fx, t) + 2.0f;
      aqFood[i].vy = 0.45f + (random(0, 6) * 0.05f);
      aqFood[i].phase = random(0, 628) / 100.0f;
      aqFood[i].active = true;
      dropped++;
    }
  }
  aqWaveAmp = max(aqWaveAmp, 4.2f);
  aqFeedCount++;
  beepTone(1318, 35);
  beepTone(1760, 40);
}

void releaseCaughtFish(unsigned long now) {
  if (caughtFishIdx < 0 || caughtFishIdx >= NUM_FISH) return;
  CyberFish& f = aqFish[caughtFishIdx];
  f.immuneUntil = now + 2200UL;
  f.happyUntil = now + 1000UL;
  f.vx = (f.x > 120.0f ? -1.0f : 1.0f) * f.baseSpeed * 2.4f;
  f.vy = 0.8f;
  for (int b = 0; b < 4; b++) {
    spawnBubbleAt(f.x + random(-8, 9), f.y + random(-5, 6), 2);
  }
  aqWaveAmp = max(aqWaveAmp, 5.0f);
  caughtFishIdx = -1;
}

void stepAquarium() {
  initAquarium();
  unsigned long now = millis();
  float t = now / 1000.0f;

  // Read IMU for dramatic liquid tilt + sensitive shake/tap splash
  if (imuReady) {
    float ax = 0, ay = 0, az = 0;
    M5.Imu.getAccelData(&ax, &ay, &az);
    // Landscape rotation=1: ay tilts left/right; stronger gain so tilt is super obvious
    float rawTilt = constrain(-ay * 1.35f, -1.0f, 1.0f);
    aqTiltX = aqTiltX * 0.72f + rawTilt * 0.28f;
    float tiltVel = fabsf(aqTiltX - aqPrevTiltX);
    aqPrevTiltX = aqTiltX;
    if (tiltVel > 0.04f) {
      aqWaveAmp = min(9.0f, aqWaveAmp + tiltVel * 14.0f);
    }

    float mag = sqrtf(ax * ax + ay * ay + az * az);
    if (fabsf(mag - aqPrevMag) > 0.35f && now > aqScaredUntil) {
      aqScaredUntil = now + 2200UL;
      aqWaveAmp = 8.8f;
      if (caughtFishIdx >= 0) releaseCaughtFish(now);
      for (int i = 0; i < NUM_FISH; i++) {
        float dir = (aqFish[i].vx >= 0) ? 1.0f : -1.0f;
        aqFish[i].vx = dir * aqFish[i].baseSpeed * 3.0f;
        aqFish[i].vy = ((i % 2 == 0) ? -1.8f : 1.8f);
        spawnBubbleAt(aqFish[i].x, aqFish[i].y, 2);
        spawnBubbleAt(aqFish[i].x + random(-10, 11), aqFish[i].y + random(-6, 7), 1);
      }
      beepTone(980, 25);
    }
    aqPrevMag = aqPrevMag * 0.65f + mag * 0.35f;
  }
  // Smoothly damp waves back to calm ripple
  aqWaveAmp = aqWaveAmp * 0.94f + 1.8f * 0.06f;

  // MiniJoyC Joystick controls the Cyber Fishing Net (corrected natural X/Y axes!)
  if (joyType != JOY_NONE && readJoystick()) {
    bool btnEdge = (joyBtnDown && !aqJoyBtnPrev);
    aqJoyBtnPrev = joyBtnDown;
    if (joyX != 0 || joyY != 0 || btnEdge) {
      netActive = true;
      netLastMoveMs = now;
      lastInteractionMs = now;
      // Right (+joyX) -> +netX, Up (+joyY) -> -netY (screen top is 0)
      netX = constrain(netX + (joyX * 0.055f), 16.0f, 224.0f);
      netY = constrain(netY - (joyY * 0.045f), 18.0f, 112.0f);
      if (fabsf((float)joyX) > 35 || fabsf((float)joyY) > 35) {
        aqWaveAmp = min(6.0f, aqWaveAmp + 0.15f);
      }
      if (btnEdge) {
        if (caughtFishIdx >= 0) {
          releaseCaughtFish(now);
          beepTone(880, 30);
        } else {
          // Try instant scoop within generous net radius
          for (int i = 0; i < NUM_FISH; i++) {
            if (now < aqFish[i].immuneUntil) continue;
            float dx = aqFish[i].x - netX;
            float dy = aqFish[i].y - netY;
            if ((dx * dx + dy * dy) <= 22.0f * 22.0f) {
              caughtFishIdx = i;
              caughtUntilMs = now + 1800UL;
              aqCatchCount++;
              beepTone(1046, 30);
              beepTone(1568, 45);
              break;
            }
          }
        }
      }
    }
  }
  if (netActive && caughtFishIdx < 0 && (now - netLastMoveMs) > 5500UL) {
    netActive = false;
  }

  // Auto-scoop if net hoop hovers right on a fish, or auto-release after 1.8s
  if (caughtFishIdx >= 0) {
    CyberFish& cf = aqFish[caughtFishIdx];
    cf.x = netX + sinf(t * 28.0f) * 2.5f;
    cf.y = netY + cosf(t * 24.0f) * 2.0f;
    cf.phase += 0.65f;
    if (now >= caughtUntilMs) {
      releaseCaughtFish(now);
    }
  } else if (netActive) {
    for (int i = 0; i < NUM_FISH; i++) {
      if (now < aqFish[i].immuneUntil) continue;
      float dx = aqFish[i].x - netX;
      float dy = aqFish[i].y - netY;
      if ((dx * dx + dy * dy) <= 13.0f * 13.0f) {
        caughtFishIdx = i;
        caughtUntilMs = now + 1800UL;
        aqCatchCount++;
        beepTone(1046, 30);
        beepTone(1568, 45);
        break;
      }
    }
  }

  // Update sinking food pellets
  for (int i = 0; i < NUM_FOOD; i++) {
    if (!aqFood[i].active) continue;
    aqFood[i].y += aqFood[i].vy;
    aqFood[i].x += sinf(t * 3.0f + aqFood[i].phase) * 0.25f + aqTiltX * 0.85f;
    aqFood[i].x = constrain(aqFood[i].x, 8.0f, 232.0f);
    if (aqFood[i].y >= 117.0f) {
      aqFood[i].active = false;
    }
  }

  // Update bubbles (drift strongly against gravity tilt!)
  for (int i = 0; i < NUM_BUBBLES; i++) {
    if (!aqBubbles[i].active) continue;
    aqBubbles[i].y -= aqBubbles[i].vy;
    aqBubbles[i].x += sinf(t * 2.5f + i) * 0.25f - aqTiltX * 2.1f;
    float surfY = aqWaterSurfaceY((int)aqBubbles[i].x, t);
    if (aqBubbles[i].y < surfY + 2.0f) {
      aqBubbles[i].y = 116.0f + random(0, 6);
      aqBubbles[i].x = (float)random(14, 226);
    }
    if (aqBubbles[i].x < 4.0f) aqBubbles[i].x = 236.0f;
    if (aqBubbles[i].x > 236.0f) aqBubbles[i].x = 4.0f;
  }

  // Update fish swimming, food chasing, and water-current drift
  bool scared = (now < aqScaredUntil);
  for (int i = 0; i < NUM_FISH; i++) {
    if (i == caughtFishIdx) continue;
    CyberFish& f = aqFish[i];
    f.phase += (scared ? 0.52f : 0.22f);

    int bestFood = -1;
    float bestDist = 9999.0f;
    if (!scared) {
      for (int k = 0; k < NUM_FOOD; k++) {
        if (!aqFood[k].active) continue;
        float dx = aqFood[k].x - f.x;
        float dy = aqFood[k].y - f.y;
        float d = dx * dx + dy * dy;
        if (d < bestDist) {
          bestDist = d;
          bestFood = k;
        }
      }
    }

    if (bestFood >= 0) {
      float dx = aqFood[bestFood].x - f.x;
      float dy = aqFood[bestFood].y - f.y;
      float dist = sqrtf(bestDist);
      if (dist < (float)(f.size + 4)) {
        aqFood[bestFood].active = false;
        f.happyUntil = now + 1200UL;
        spawnBubbleAt(f.x, f.y - 4.0f, 2);
        beepTone(1568, 22);
      } else {
        float chaseSpd = f.baseSpeed * 1.85f;
        f.vx = f.vx * 0.84f + (dx / dist) * chaseSpd * 0.16f;
        f.vy = f.vy * 0.84f + (dy / dist) * chaseSpd * 0.16f;
      }
    } else if (!scared) {
      float dir = (f.vx >= 0.0f) ? 1.0f : -1.0f;
      f.vx = f.vx * 0.94f + (dir * f.baseSpeed + aqTiltX * 0.55f) * 0.06f;
      f.vy = f.vy * 0.92f + sinf(t * 1.2f + f.phase * 0.3f) * 0.08f;
    } else {
      f.vx *= 0.96f;
      f.vy *= 0.94f;
    }

    f.x += f.vx;
    f.y += f.vy;

    float marginX = (float)(f.size + 6);
    if (f.x < marginX) { f.x = marginX; f.vx = fabsf(f.vx); }
    if (f.x > 240.0f - marginX) { f.x = 240.0f - marginX; f.vx = -fabsf(f.vx); }
    float minY = aqWaterSurfaceY((int)f.x, t) + (float)(f.size / 2 + 5);
    if (f.y < minY) { f.y = minY; f.vy = fabsf(f.vy) * 0.6f; }
    if (f.y > 106.0f) { f.y = 106.0f; f.vy = -fabsf(f.vy) * 0.6f; }
  }
}

void drawAquariumPage() {
  initAquarium();
  unsigned long now = millis();
  float t = now / 1000.0f;
  bool night = isNightTime();
  bool scared = (now < aqScaredUntil);

  // Dark air/glass above water surface
  canvas.fillSprite(0x0001);

  // Dynamic tilted liquid water column-by-column (2px strips for ultra-smooth 30 FPS slant!)
  uint16_t topWater  = night ? 0x0068 : 0x018F;
  uint16_t midWater  = night ? 0x0025 : 0x00E9;
  uint16_t deepWater = night ? 0x0003 : 0x0065;
  uint16_t surfCol   = night ? C_CYAN : 0x7FFF;
  for (int x = 0; x < 240; x += 2) {
    int sy = (int)aqWaterSurfaceY(x, t);
    int midY = min(118, sy + 28);
    int deepY = min(118, sy + 64);
    if (midY > sy) canvas.fillRect(x, sy, 2, midY - sy, topWater);
    if (deepY > midY) canvas.fillRect(x, midY, 2, deepY - midY, midWater);
    if (118 > deepY) canvas.fillRect(x, deepY, 2, 118 - deepY, deepWater);
    // Bright liquid meniscus crest
    canvas.fillRect(x, sy, 2, 2, surfCol);
  }

  // Seabed sand & glowing cyber pebbles
  canvas.fillRect(0, 118, 240, 17, night ? 0x1082 : 0x2124);
  canvas.drawFastHLine(0, 118, 240, night ? 0x1947 : 0x3A29);
  canvas.fillCircle(28, 126, 4, night ? 0x0262 : 0x4228);
  canvas.fillCircle(122, 127, 5, night ? 0x18E3 : 0x52AA);
  canvas.fillCircle(206, 125, 4, night ? 0x2084 : 0x4228);

  // Strongly swaying pixel seaweed (leans visibly with water tilt!)
  const int weedX[6] = {18, 30, 82, 158, 212, 224};
  const int weedH[6] = {34, 24, 28, 32, 26, 36};
  for (int w = 0; w < 6; w++) {
    uint16_t wCol = (w % 2 == 0) ? (night ? 0x04A6 : C_MINT) : (night ? 0x0384 : 0x05E8);
    int bx = weedX[w];
    for (int s = 0; s < weedH[w]; s += 4) {
      int sway = (int)(sinf(t * 2.4f + w * 1.1f + s * 0.14f) * (s * 0.16f) + aqTiltX * s * 0.55f);
      canvas.fillRect(bx + sway - 1, 118 - s - 3, 3, 4, wCol);
    }
  }

  // Rising bubbles
  for (int i = 0; i < NUM_BUBBLES; i++) {
    if (!aqBubbles[i].active) continue;
    canvas.drawCircle((int)aqBubbles[i].x, (int)aqBubbles[i].y, aqBubbles[i].r, night ? 0x56DF : C_CYAN);
  }

  // Golden sinking food pellets
  for (int i = 0; i < NUM_FOOD; i++) {
    if (!aqFood[i].active) continue;
    canvas.fillCircle((int)aqFood[i].x, (int)aqFood[i].y, 2, C_AMBER);
    canvas.drawPixel((int)aqFood[i].x - 1, (int)aqFood[i].y - 1, C_TEXT);
  }

  // Draw all 5 cyber fish
  for (int i = 0; i < NUM_FISH; i++) {
    const CyberFish& f = aqFish[i];
    int fx = (int)f.x;
    int fy = (int)f.y;
    int dir = (f.vx >= 0.0f) ? 1 : -1;
    int rx = f.size;
    int ry = max(4, f.size * 5 / 9);
    int wag = (int)(sinf(f.phase) * 3.5f);

    int tx = fx - dir * rx;
    canvas.fillTriangle(
        tx, fy,
        tx - dir * (rx / 2 + 3), fy - ry + wag,
        tx - dir * (rx / 2 + 3), fy + ry + wag,
        f.finCol);
    canvas.fillTriangle(
        fx - dir * 2, fy - ry,
        fx + dir * 2, fy - ry,
        fx - dir * 4, fy - ry - 4,
        f.finCol);
    canvas.fillEllipse(fx, fy, rx, ry, f.bodyCol);
    canvas.drawFastVLine(fx - dir * 2, fy - ry + 1, ry * 2 - 2, f.stripeCol);
    canvas.drawFastVLine(fx - dir * 3, fy - ry + 2, ry * 2 - 4, f.stripeCol);

    int ex = fx + dir * (rx - 4);
    int ey = fy - 1;
    canvas.fillCircle(ex, ey, 2, C_TEXT);
    canvas.drawPixel(ex + dir, ey, C_BG);

    // Startled "!" icon when shaken!
    if (scared) {
      canvas.setTextDatum(BC_DATUM);
      canvas.setTextColor(C_AMBER, midWater);
      canvas.drawString("!", fx, fy - ry - 2, 1);
    } else if (now < f.happyUntil) {
      canvas.drawPixel(fx, fy - ry - 5, C_AMBER);
      canvas.drawPixel(fx - 2, fy - ry - 7, C_CORAL);
      canvas.drawPixel(fx + 2, fy - ry - 7, C_CORAL);
    }
  }

  // Draw Cyber Fishing Net when joystick is active!
  if (netActive) {
    int nx = (int)netX;
    int ny = (int)netY;
    uint16_t hoopCol = (caughtFishIdx >= 0) ? C_AMBER : C_CYAN;
    uint16_t meshCol = (caughtFishIdx >= 0) ? 0xFD20 : 0x56DF;
    // Handle pole extending up toward top-right corner
    canvas.drawLine(nx + 9, ny - 9, min(239, nx + 55), max(0, ny - 55), C_TEXT);
    canvas.drawLine(nx + 10, ny - 9, min(239, nx + 56), max(0, ny - 55), hoopCol);
    // Mesh criss-cross inside hoop
    canvas.drawLine(nx - 9, ny - 4, nx + 9, ny - 4, meshCol);
    canvas.drawLine(nx - 10, ny + 3, nx + 10, ny + 3, meshCol);
    canvas.drawLine(nx - 4, ny - 9, nx - 4, ny + 9, meshCol);
    canvas.drawLine(nx + 4, ny - 9, nx + 4, ny + 9, meshCol);
    // Outer glowing net ring
    canvas.drawCircle(nx, ny, 12, hoopCol);
    canvas.drawCircle(nx, ny, 13, C_TEXT);
  }

  // Top-left catch score badge (when you've caught fish)
  if (aqCatchCount > 0 || netActive) {
    char cbuf[16];
    snprintf(cbuf, sizeof(cbuf), "NET:%d", aqCatchCount);
    canvas.setTextDatum(TL_DATUM);
    canvas.setTextColor(C_AMBER, 0x0001);
    canvas.drawString(cbuf, 4, 2, 1);
  }

  // Top-right subtle clock
  canvas.setTextDatum(TR_DATUM);
  canvas.setTextColor(C_CYAN, 0x0001);
  canvas.drawString(hub.timeStr, 236, 2, 1);

  if ((now - aqEnteredMs) < 3500UL) {
    canvas.setTextDatum(BC_DATUM);
    canvas.setTextColor(C_TEXT, night ? 0x1082 : 0x2124);
    canvas.drawString("A:Feed  Joy:Net  Tilt/Shake!", 120, 133, 1);
  }

  canvas.pushSprite(0, 0);
}

void drawEnergyPage() {
  canvas.fillSprite(C_BG);
  drawTopBar();

  // Big live total power (left top, y: 25..49)
  uint16_t wCol = (hub.pwrWatts >= 140.0f) ? C_CORAL : ((hub.pwrWatts >= 90.0f) ? C_AMBER : C_CYAN);
  char wBuf[20];
  snprintf(wBuf, sizeof(wBuf), "%.1fW", hub.pwrWatts);
  canvas.setTextDatum(ML_DATUM);
  canvas.setTextColor(wCol, C_BG);
  canvas.drawString(wBuf, 8, 37, 4);

  // Left live TOU tariff pill (y: 51..68)
  uint16_t pillBg = 0x18E3, pillBorder = C_MUTED, pillTxt = C_TEXT;
  const char* perTag = "FLAT";
  if (hub.pwrPeriod == "valley") {
    pillBg = 0x0262; pillBorder = C_MINT; pillTxt = C_MINT; perTag = "VALLEY";
  } else if (hub.pwrPeriod == "peak") {
    pillBg = 0x4200; pillBorder = C_AMBER; pillTxt = C_AMBER; perTag = "PEAK";
  }
  canvas.fillRoundRect(8, 51, 104, 17, 4, pillBg);
  canvas.drawRoundRect(8, 51, 104, 17, 4, pillBorder);
  char pBuf[20];
  snprintf(pBuf, sizeof(pBuf), "%s %.3f", perTag, hub.pwrPrice);
  canvas.setTextDatum(MC_DATUM);
  canvas.setTextColor(pillTxt, pillBg);
  canvas.drawString(pBuf, 60, 60, 1);

  // Right stacked daily kWh & today + est monthly cost
  char dayBuf[24];
  snprintf(dayBuf, sizeof(dayBuf), "%.2fkWh", hub.pwrKwh);
  canvas.setTextDatum(MR_DATUM);
  canvas.setTextColor(C_MINT, C_BG);
  canvas.drawString(dayBuf, 232, 34, 2);

  char monBuf[24];
  snprintf(monBuf, sizeof(monBuf), "Y%.2f ~%.0f/m", hub.pwrDayCny, hub.pwrMonCny);
  canvas.setTextColor(C_AMBER, C_BG);
  canvas.drawString(monBuf, 232, 56, 2);

  // Power load bar (0..180W scale)
  canvas.fillRoundRect(8, 73, 224, 7, 3, 0x2104);
  int barW = constrain((int)(hub.pwrWatts * 224.0f / 180.0f), (hub.pwrWatts > 1.0f ? 6 : 0), 224);
  if (barW > 0) {
    canvas.fillRoundRect(8, 73, barW, 7, 3, wCol);
  }

  // Top 3 power-drawing devices strip
  for (int i = 0; i < hub.pwrTopCount && i < 3; i++) {
    int bx = 8 + i * 76;
    canvas.fillRoundRect(bx, 85, 72, 22, 4, 0x10A3);
    canvas.drawRoundRect(bx, 85, 72, 22, 4, C_BORDER);
    char tbuf[18];
    snprintf(tbuf, sizeof(tbuf), "%s %dW", hub.pwrTopName[i], hub.pwrTopW[i]);
    canvas.setTextDatum(MC_DATUM);
    canvas.setTextColor(i == 0 ? C_AMBER : C_TEXT, 0x10A3);
    canvas.drawString(tbuf, bx + 36, 97, 2);
  }

  drawBottomBar("P9:Energy A:Sync", "Hold B:Home");
  canvas.pushSprite(0, 0);
}

void drawOverlay(const char* title, const char* subtitle, uint16_t accent, int vuLevel = -1, float sec = 0.0f) {
  canvas.fillSprite(C_BG);
  canvas.drawRoundRect(4, 4, 232, 127, 10, accent);

  canvas.setTextDatum(MC_DATUM);
  canvas.setTextColor(accent, C_BG);
  canvas.drawString(title, 120, 32, 4);

  canvas.setTextColor(C_MUTED, C_BG);
  canvas.drawString(subtitle, 120, 58, 2);

  if (vuLevel >= 0) {
    // 14-bar live audio VU meter
    int bars = 14;
    int activeBars = map(constrain(vuLevel, 0, 100), 0, 100, 1, bars);
    for (int i = 0; i < bars; i++) {
      int x = 22 + i * 14;
      int h = 10 + (i < activeBars ? (14 + (i % 3) * 6) : 0);
      uint16_t col = (i < activeBars) ? (i > 10 ? C_AMBER : accent) : 0x2104;
      canvas.fillRoundRect(x, 102 - h, 10, h, 3, col);
    }
    char tbuf[16];
    snprintf(tbuf, sizeof(tbuf), "%.1fs", sec);
    canvas.setTextColor(C_TEXT, C_BG);
    canvas.drawString(tbuf, 120, 118, 1);
  }
  canvas.pushSprite(0, 0);
}

void renderCurrentPage() {
  if (screenSleeping) return;
  if (currentPage == 0) drawDashboard();
  else if (currentPage == 1) drawModePage();
  else if (currentPage == 2) drawThemePage();
  else if (currentPage == 3) drawSpeakerPage();
  else if (currentPage == 4) drawRobotPage();
  else if (currentPage == 5) drawClusterPage();
  else if (currentPage == 6) drawRogPage();
  else if (currentPage == 7) drawAquariumPage();
  else drawEnergyPage();
}

// ---------------------------------------------------------------------------
// Hub HTTP Actions
// ---------------------------------------------------------------------------

void pollHubStatus() {
  if (WiFi.status() != WL_CONNECTED) {
    hub.hubOk = false;
    return;
  }
  HTTPClient http;
  String joyTag = joyScanInfo;
  if (joyType == JOY_MINI && lastRawAdcX >= 0) {
    char jbuf[40];
    snprintf(jbuf, sizeof(jbuf), "MINI_%d_%d_b%d", lastRawAdcX, lastRawAdcY, lastRawBtn);
    joyTag = jbuf;
  }
  joyTag.replace(" ", "_");
  String url = String("http://") + HUB_HOST + ":" + HUB_PORT + "/api/stick/status?token=" + HUB_TOKEN + "&joy=" + joyTag;
  http.setTimeout(1200);
  if (!http.begin(url)) return;
  int code = http.GET();
  if (code == 200) {
    JsonDocument doc;
    if (!deserializeJson(doc, http.getString())) {
      hub.timeStr  = doc["time"] | "--:--";
      hub.dateStr  = doc["date"] | "";
      hub.temp     = doc["temp"] | 0;
      hub.tmin     = doc["tmin"] | 0;
      hub.tmax     = doc["tmax"] | 0;
      hub.hum      = doc["hum"] | 0;
      hub.cond     = doc["cond"] | "Cloudy";
      hub.icon     = doc["icon"] | "cloud";
      hub.mode     = doc["mode"] | "cn";
      hub.theme    = doc["theme"] | "cyber";
      hub.audio    = doc["audio"] | "hybrid";
      hub.target   = doc["target"] | "living";
      hub.scOnline = doc["sc_ok"] | false;
      hub.scBatt   = doc["sc_batt"] | -1;
      hub.alert    = doc["alert"] | "";
      hub.hubOk    = true;

      JsonArray cl = doc["cl"].as<JsonArray>();
      if (!cl.isNull()) {
        int idx = 0;
        for (JsonObject item : cl) {
          if (idx >= MAX_CLUSTER) break;
          strncpy(clusterNodes[idx].name, item["n"] | "?", sizeof(clusterNodes[idx].name) - 1);
          clusterNodes[idx].name[sizeof(clusterNodes[idx].name) - 1] = '\0';
          clusterNodes[idx].up  = (item["up"] | 0) != 0;
          clusterNodes[idx].cpu = item["c"] | -1;
          clusterNodes[idx].ram = item["r"] | -1;
          strncpy(clusterNodes[idx].task, item["t"] | "", sizeof(clusterNodes[idx].task) - 1);
          clusterNodes[idx].task[sizeof(clusterNodes[idx].task) - 1] = '\0';
          idx++;
        }
        clusterCount = idx;
      }

      JsonObject rog = doc["rog"].as<JsonObject>();
      if (!rog.isNull()) {
        hub.rogTrack    = rog["v"] | false;
        hub.rogFaces    = rog["f"] | 0;
        hub.rogSitMin   = rog["sit"] | 0;
        hub.rogSitLim   = rog["lim"] | 30;
        hub.rogTodayMin = rog["tod"] | 0;
        hub.rogTooClose = rog["cls"] | false;
        hub.rogMusic    = rog["m"] | "off";
        hub.rogBass     = rog["b"] | 0;
        hub.rogMid      = rog["md"] | 0;
        hub.rogHigh     = rog["hi"] | 0;
      }

      JsonObject pwr = doc["pwr"].as<JsonObject>();
      if (!pwr.isNull()) {
        hub.pwrWatts  = pwr["w"] | 0.0f;
        hub.pwrKwh    = pwr["kwh"] | 0.0f;
        hub.pwrDayCny = pwr["day"] | 0.0f;
        hub.pwrMonCny = pwr["mon"] | 0.0f;
        hub.pwrPeriod = pwr["per"] | "valley";
        hub.pwrPrice  = pwr["pr"]  | 0.288f;
        JsonArray top = pwr["top"].as<JsonArray>();
        int tidx = 0;
        if (!top.isNull()) {
          for (JsonArray pair : top) {
            if (tidx >= 3) break;
            const char* nm = pair[0] | "?";
            strncpy(hub.pwrTopName[tidx], nm, sizeof(hub.pwrTopName[tidx]) - 1);
            hub.pwrTopName[tidx][sizeof(hub.pwrTopName[tidx]) - 1] = '\0';
            hub.pwrTopW[tidx] = pair[1] | 0;
            tidx++;
          }
        }
        hub.pwrTopCount = tidx;
      }

      if (hub.alert.length() > 0 && hub.alert != lastAlertSeen) {
        lastAlertSeen = hub.alert;
        if (screenSleeping) {
          brightnessStep = 1;
          applyBrightness();
        }
        beepTone(1046, 70);
        beepTone(1318, 90);
      } else if (hub.alert.length() == 0) {
        lastAlertSeen = "";
      }
    }
  } else {
    hub.hubOk = false;
  }
  http.end();
}

void toggleEnglishMode() {
  String nextMode = (hub.mode == "en") ? "normal" : "english";
  drawOverlay("SWITCHING...", nextMode == "english" ? "Grade-4 English" : "Chinese Mode", C_MINT);
  HTTPClient http;
  String url = String("http://") + HUB_HOST + ":" + HUB_PORT + "/api/mode?token=" + HUB_TOKEN;
  http.setTimeout(5000);
  if (http.begin(url)) {
    http.addHeader("Content-Type", "application/json");
    String body = String("{\"mode\":\"") + nextMode + "\",\"announce\":true}";
    int code = http.POST(body);
    if (code == 200) {
      hub.mode = (nextMode == "english") ? "en" : "cn";
      beepTone(1046, 60);
      beepTone(1396, 80);
    } else {
      beepTone(400, 120);
    }
    http.end();
  }
  renderCurrentPage();
}

void cycleAvatarTheme(int delta = 1) {
  int idx = 0;
  for (int i = 0; i < NUM_THEMES; i++) {
    if (hub.theme == THEMES[i]) {
      idx = (i + delta + NUM_THEMES) % NUM_THEMES;
      break;
    }
  }
  String nextTheme = THEMES[idx];
  String up = nextTheme;
  up.toUpperCase();
  drawOverlay("AVATAR", ("Loading " + up + "...").c_str(), C_AMBER);

  HTTPClient http;
  String url = String("http://") + HUB_HOST + ":" + HUB_PORT + "/api/theme?token=" + HUB_TOKEN;
  http.setTimeout(3500);
  if (http.begin(url)) {
    http.addHeader("Content-Type", "application/json");
    String body = String("{\"theme\":\"") + nextTheme + "\",\"async\":true}";
    int code = http.POST(body);
    if (code == 200) {
      hub.theme = nextTheme;
      beepTone(1174, 70);
    } else {
      beepTone(400, 120);
    }
    http.end();
  }
  renderCurrentPage();
}

void cycleSpeakerTarget(int delta = 1) {
  int nextIdx = (currentSpeakerIndex() + delta + NUM_SPEAKERS) % NUM_SPEAKERS;
  const SpeakerOpt& sp = SPEAKERS[nextIdx];
  drawOverlay("SPEAKER", sp.label, C_CYAN);

  HTTPClient http;
  String url = String("http://") + HUB_HOST + ":" + HUB_PORT + "/api/audio_output?token=" + HUB_TOKEN;
  http.setTimeout(5000);
  if (http.begin(url)) {
    http.addHeader("Content-Type", "application/json");
    String body = String("{\"output\":\"") + sp.output + "\",\"target\":\"" + sp.target + "\"}";
    int code = http.POST(body);
    if (code == 200) {
      hub.audio = sp.output;
      if (strlen(sp.target) > 0) hub.target = sp.target;
    }
    http.end();
  }
  renderCurrentPage();
}

void cycleRogMusicMode() {
  int idx = 0;
  for (int i = 0; i < NUM_MUSIC_MODES; i++) {
    if (hub.rogMusic == MUSIC_MODES[i]) {
      idx = (i + 1) % NUM_MUSIC_MODES;
      break;
    }
  }
  String nextMode = MUSIC_MODES[idx];
  String up = nextMode;
  up.toUpperCase();
  drawOverlay("MUSIC LED", (nextMode == "off") ? "Turning OFF..." : ("Mode: " + up).c_str(), C_CYAN);

  HTTPClient http;
  String endpoint = (nextMode == "off") ? "/api/music/stop" : "/api/music/start";
  String url = String("http://") + HUB_HOST + ":" + HUB_PORT + endpoint + "?token=" + HUB_TOKEN;
  http.setTimeout(4000);
  if (http.begin(url)) {
    http.addHeader("Content-Type", "application/json");
    String body = (nextMode == "off") ? "{}" : (String("{\"mode\":\"") + nextMode + "\"}");
    int code = http.POST(body);
    if (code == 200) {
      if (nextMode != "off") {
        HTTPClient http2;
        String url2 = String("http://") + HUB_HOST + ":" + HUB_PORT + "/api/music/config?token=" + HUB_TOKEN;
        if (http2.begin(url2)) {
          http2.addHeader("Content-Type", "application/json");
          http2.POST(body);
          http2.end();
        }
      }
      hub.rogMusic = nextMode;
      beepTone(nextMode == "off" ? 700 : 1244, 65);
    } else {
      beepTone(400, 120);
    }
    http.end();
  }
  renderCurrentPage();
}

void toggleRogTracking() {
  bool nextOn = !hub.rogTrack;
  drawOverlay("ROG VISION", nextOn ? "Starting Track..." : "Stopping Track...", nextOn ? C_MINT : C_AMBER);

  HTTPClient http;
  String endpoint = nextOn ? "/api/vision/start" : "/api/vision/stop";
  String url = String("http://") + HUB_HOST + ":" + HUB_PORT + endpoint + "?token=" + HUB_TOKEN;
  http.setTimeout(5000);
  if (http.begin(url)) {
    http.addHeader("Content-Type", "application/json");
    int code = http.POST("{}");
    if (code == 200) {
      hub.rogTrack = nextOn;
      beepTone(nextOn ? 1318 : 660, 75);
    } else {
      beepTone(400, 120);
    }
    http.end();
  }
  renderCurrentPage();
}

void sendRobotHeadMove(int yaw, int pitch, int speed = 180) {
  if (WiFi.status() != WL_CONNECTED) return;
  HTTPClient http;
  String url = String("http://") + HUB_HOST + ":" + HUB_PORT + "/api/move?token=" + HUB_TOKEN;
  http.setTimeout(800);
  if (http.begin(url)) {
    http.addHeader("Content-Type", "application/json");
    char body[80];
    snprintf(body, sizeof(body), "{\"yaw\":%d,\"pitch\":%d,\"speed\":%d,\"async\":true}", yaw, pitch, speed);
    http.POST((uint8_t*)body, strlen(body));
    http.end();
  }
}

void refreshClusterNow() {
  if (WiFi.status() != WL_CONNECTED) return;
  drawOverlay("CLUSTER", "Refreshing 5 hosts...", C_CYAN);
  HTTPClient http;
  String url = String("http://") + HUB_HOST + ":" + HUB_PORT + "/api/cluster?refresh=1&token=" + HUB_TOKEN;
  http.setTimeout(6000);
  if (http.begin(url)) {
    http.GET();
    http.end();
  }
  pollHubStatus();
  renderCurrentPage();
}

void triggerRobotLook() {
  if (WiFi.status() != WL_CONNECTED) return;
  drawOverlay("LOOKING", "StackChan snapping...", C_CYAN);
  HTTPClient http;
  String url = String("http://") + HUB_HOST + ":" + HUB_PORT + "/api/siri?format=json&token=" + HUB_TOKEN;
  http.setTimeout(25000);
  if (http.begin(url)) {
    http.addHeader("Content-Type", "application/json");
    String body = "{\"q\":\"拍张照看看你面前有什么，用一句话自然告诉我\"}";
    int code = http.POST(body);
    if (code == 200) {
      drawOverlay("SPEAKING", (hub.audio == "builtin") ? "StackChan describing" : "HomePod describing", C_MINT);
      delay(2500);
    } else {
      drawOverlay("LOOK ERR", "Check StackChan", C_CORAL);
      delay(900);
    }
    http.end();
  }
  renderCurrentPage();
}

// ---------------------------------------------------------------------------
// Streamed HTTP Chunked Push-to-Talk Walkie-Talkie (Zero PSRAM needed!)
// ---------------------------------------------------------------------------

void runPushToTalk() {
  if (WiFi.status() != WL_CONNECTED) {
    drawOverlay("WIFI...", "Reconnecting...", C_AMBER);
    WiFi.reconnect();
    unsigned long wt = millis();
    while (WiFi.status() != WL_CONNECTED && (millis() - wt) < 4000) {
      delay(100);
    }
  }
  if (WiFi.status() != WL_CONNECTED) {
    drawOverlay("OFFLINE", "Wi-Fi not ready", C_CORAL);
    beepTone(400, 150);
    delay(900);
    renderCurrentPage();
    return;
  }

  digitalWrite(PIN_LED, LOW); // Red TX LED ON
  beepTone(1200, 45);

  WiFiClient client;
  client.setTimeout(25);
  client.setNoDelay(true);
  if (!client.connect(HUB_HOST, HUB_PORT)) {
    digitalWrite(PIN_LED, HIGH);
    drawOverlay("HUB ERROR", "Cannot reach Mac", C_CORAL);
    beepTone(380, 160);
    delay(900);
    renderCurrentPage();
    return;
  }

  // Send HTTP/1.1 Chunked POST headers
  client.printf("POST /api/stick/voice?token=%s HTTP/1.1\r\n", HUB_TOKEN);
  client.printf("Host: %s:%d\r\n", HUB_HOST, HUB_PORT);
  client.print("Content-Type: audio/pcm;rate=16000;bits=16;channels=1\r\n");
  client.print("Transfer-Encoding: chunked\r\n");
  client.print("Connection: close\r\n\r\n");

  // Release Hat I2C on GPIO0 before claiming GPIO0 as PDM Mic CLK!
  setJoyLed(0, 0, 0);
  releaseHatI2C();
  initMicI2S();
  i2s_zero_dma_buffer(I2S_NUM_0);
  // Discard first 128ms of PDM mic startup transient
  size_t bytesRead = 0;
  for (int i = 0; i < 2; i++) {
    i2s_read(I2S_NUM_0, pcmBuf, CHUNK_BYTES, &bytesRead, pdMS_TO_TICKS(100));
  }

  unsigned long startMs = millis();
  unsigned long lastUiMs = 0;
  unsigned long totalBytes = 0;
  const char* modeTag = (hub.mode == "en") ? "EN G4 - Speak now" : "CN - Speak now";
  uint16_t recCol = (hub.mode == "en") ? C_MINT : C_CYAN;
  // Draw full LISTENING frame ONCE before capturing so SPI LCD never starves I2S DMA!
  drawOverlay("LISTENING", modeTag, recCol, 15, 0.0f);

  while (true) {
    M5.update();
    unsigned long elapsed = millis() - startMs;
    if (!M5.BtnA.isPressed() && elapsed > 350) break;
    if (elapsed > 25000) break;

    bytesRead = 0;
    esp_err_t err = i2s_read(I2S_NUM_0, pcmBuf, CHUNK_BYTES, &bytesRead, pdMS_TO_TICKS(120));
    if (err == ESP_OK && bytesRead > 0) {
      // Stream HTTP chunk immediately so I2S DMA never overflows
      char hdr[16];
      snprintf(hdr, sizeof(hdr), "%X\r\n", (unsigned int)bytesRead);
      client.print(hdr);
      client.write((const uint8_t*)pcmBuf, bytesRead);
      client.print("\r\n");
      totalBytes += bytesRead;

      // Lightweight partial VU bar update every ~220ms (<1.5ms SPI time!)
      if (millis() - lastUiMs >= 220) {
        lastUiMs = millis();
        int32_t sum = 0;
        int samples = bytesRead / 2;
        for (int i = 0; i < samples; i++) sum += pcmBuf[i];
        int32_t mean = sum / (samples > 0 ? samples : 1);
        int32_t peak = 0;
        for (int i = 0; i < samples; i++) {
          int32_t v = abs((int32_t)pcmBuf[i] - mean);
          if (v > peak) peak = v;
        }
        int barW = constrain((int)(peak / 32), 8, 200);
        M5.Lcd.fillRect(20, 82, 200, 14, 0x2104);
        M5.Lcd.fillRect(20, 82, barW, 14, barW > 155 ? C_AMBER : recCol);
      }
    }
  }

  stopMicI2S();
  if (joyType != JOY_NONE) {
    initHatI2C(false);
    setJoyLed(0, 0, 0);
  }
  digitalWrite(PIN_LED, HIGH); // Red TX LED OFF
  beepTone(880, 45);

  // Terminate chunked stream
  client.print("0\r\n\r\n");
  drawOverlay("THINKING", "Hermes is thinking...", C_PURPLE);

  // Read HTTP response non-blockingly and stop the millisecond complete JSON arrives (zero 25s readString hang!)
  unsigned long waitStart = millis();
  String rawResp;
  rawResp.reserve(768);
  bool inJson = false;
  bool inStr = false;
  bool escaped = false;
  int braceDepth = 0;
  bool jsonDone = false;

  while ((millis() - waitStart) < 22000 && !jsonDone) {
    int avail = client.available();
    if (avail > 0) {
      char rbuf[256];
      int n = client.read((uint8_t*)rbuf, min(avail, (int)sizeof(rbuf)));
      for (int i = 0; i < n; i++) {
        char c = rbuf[i];
        rawResp += c;
        if (!inJson) {
          if (c == '{') {
            inJson = true;
            braceDepth = 1;
          }
        } else {
          if (escaped) {
            escaped = false;
          } else if (c == '\\' && inStr) {
            escaped = true;
          } else if (c == '"') {
            inStr = !inStr;
          } else if (!inStr) {
            if (c == '{') braceDepth++;
            else if (c == '}') {
              braceDepth--;
              if (braceDepth == 0) {
                jsonDone = true;
                break;
              }
            }
          }
        }
      }
    } else if (!client.connected()) {
      break;
    } else {
      delay(10);
    }
  }
  client.stop();

  int jsonIdx = rawResp.indexOf('{');
  bool ok = false;
  int estSpeakMs = 4500;
  String errMsg = "No reply";
  if (jsonIdx >= 0) {
    JsonDocument doc;
    if (!deserializeJson(doc, rawResp.substring(jsonIdx))) {
      ok = doc["ok"] | false;
      if (doc["mode"].is<const char*>()) hub.mode = doc["mode"].as<String>();
      if (doc["theme"].is<const char*>()) hub.theme = doc["theme"].as<String>();
      if (doc["est_speak_ms"].is<int>()) estSpeakMs = doc["est_speak_ms"].as<int>();
      if (!ok) errMsg = doc["error"] | "No speech";
    }
  }

  if (ok) {
    // Wait for HomePod TTS synth + AirPlay buffer (~2.5s), then display SPEAKING synced with audio!
    drawOverlay("STARTING...", "Sending to HomePod", C_CYAN);
    unsigned long prepEnd = millis() + 2500;
    while (millis() < prepEnd) {
      M5.update();
      if (M5.BtnA.wasPressed() || M5.BtnB.wasPressed()) break;
      delay(25);
    }
    const char* spkMsg = (hub.audio == "builtin") ? "Playing on StackChan" : "Playing on HomePod";
    drawOverlay("SPEAKING", spkMsg, C_MINT);
    unsigned long spkEnd = millis() + (unsigned long)constrain(estSpeakMs, 2500, 14000);
    while (millis() < spkEnd) {
      M5.update();
      if (M5.BtnA.wasPressed() || M5.BtnB.wasPressed()) break;
      delay(25);
    }
  } else {
    drawOverlay("TRY AGAIN", errMsg.c_str(), C_AMBER);
    delay(1100);
  }
  renderCurrentPage();
}

// ---------------------------------------------------------------------------
// Setup & Main Loop
// ---------------------------------------------------------------------------

void connectWiFi() {
  drawOverlay("CONNECTING", WIFI_SSID, C_CYAN);
  WiFi.persistent(false);
  WiFi.setAutoReconnect(true);
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  unsigned long t0 = millis();
  while (WiFi.status() != WL_CONNECTED && (millis() - t0) < 15000) {
    delay(250);
  }
}

void setup() {
  M5.begin(true, true, true);
  imuReady = (M5.Imu.Init() == 0);
  pinMode(PIN_LED, OUTPUT);
  digitalWrite(PIN_LED, HIGH);

  // Restore last page & brightness cleanly when waking from Stage-2 Deep Sleep
  if (esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_EXT0) {
    if (rtcSavedPage >= 0 && rtcSavedPage < NUM_PAGES) currentPage = rtcSavedPage;
    if (rtcSavedBright >= 0 && rtcSavedBright <= 2) {
      brightnessStep = rtcSavedBright;
      savedBrightnessStep = rtcSavedBright;
    }
  }

  M5.Lcd.setRotation(1); // Landscape: USB left, M5 big button right
  M5.Axp.ScreenBreath(BRIGHTNESS_LEVELS[brightnessStep]); // Comfortable 68% default (0-100 scale)
  canvas.setColorDepth(8); // 32.4 KB sprite -> smooth flicker-free UI with huge free heap!
  canvas.createSprite(240, 135);

  connectWiFi();
  initHatI2C(true); // Run AFTER Wi-Fi so Hat's STM32 has >1.5s to finish booting!
  pollHubStatus();
  renderCurrentPage();
  // Ensure wake button is released before entering loop() so waking never triggers a stray tap
  unsigned long relWait = millis();
  while (digitalRead(BUTTON_A_PIN) == LOW && (millis() - relWait) < 400UL) {
    delay(10);
  }
  M5.update();
  lastPollMs = millis();
  lastDrawMs = millis();
  lastInteractionMs = millis();
}

void loop() {
  M5.update();
  M5.Beep.update();

  // Power button short press -> wake if sleeping, else cycle brightness (68% -> 52% -> 36% -> sleep)
  if (M5.Axp.GetBtnPress() == 2) {
    lastInteractionMs = millis();
    if (screenSleeping) {
      wakeScreen();
      renderCurrentPage();
      if ((millis() - lastPollMs) > 10000) {
        pollHubStatus();
        lastPollMs = millis();
        renderCurrentPage();
      }
      return;
    }
    brightnessStep = (brightnessStep + 1) % 4;
    applyBrightness();
    if (!screenSleeping) renderCurrentPage();
    return;
  }

  // Side Button B -> wake, short tap = next page, long hold (>=420ms) = jump straight to Home (Page 0)
  if (M5.BtnB.wasPressed()) {
    lastInteractionMs = millis();
    if (screenSleeping) {
      wakeScreen();
      renderCurrentPage();
      if ((millis() - lastPollMs) > 10000) {
        pollHubStatus();
        lastPollMs = millis();
        renderCurrentPage();
      }
      return;
    }
    unsigned long bDownMs = millis();
    bool jumpedHome = false;
    while (M5.BtnB.isPressed()) {
      M5.update();
      if ((millis() - bDownMs) >= 420UL) {
        currentPage = 0;
        jumpedHome = true;
        beepTone(1760, 45);
        renderCurrentPage();
        break;
      }
      delay(15);
    }
    if (!jumpedHome) {
      currentPage = (currentPage + 1) % NUM_PAGES;
      if ((currentPage == 4 || currentPage == 7) && joyType == JOY_NONE) {
        initHatI2C(true);
      }
      if (currentPage == 7) {
        aqEnteredMs = millis();
        lastAqFrameMs = 0;
      }
      beepTone(1400, 25);
      renderCurrentPage();
    }
    lastInteractionMs = millis();
    return;
  }

  // Front Big M5 Button A:
  //   - From sleep: Tap = wake + sync; Hold (>=220ms) = wake AND start Push-to-Talk in one press!
  //   - Awake Page 0 (Dashboard): Hold to Talk!
  //   - Awake Page 1/2/3: Short tap = action, Hold (>=320ms) = Talk!
  if (M5.BtnA.wasPressed()) {
    bool wokeFromSleep = screenSleeping;
    if (wokeFromSleep) {
      wakeScreen();
      renderCurrentPage();
    }
    lastInteractionMs = millis();

    unsigned long downMs = millis();
    unsigned long holdThreshold = wokeFromSleep ? 220UL : (currentPage == 0 ? 180UL : (currentPage == 6 ? 420UL : 320UL));
    bool startedPtt = false;
    bool handledHold = false;
    while (M5.BtnA.isPressed()) {
      M5.update();
      if ((millis() - downMs) >= holdThreshold) {
        if (!wokeFromSleep && currentPage == 6) {
          handledHold = true;
          toggleRogTracking();
        } else {
          startedPtt = true;
          runPushToTalk();
        }
        break;
      }
      delay(15);
    }
    lastInteractionMs = millis();
    if (!startedPtt && !handledHold) {
      if (wokeFromSleep) {
        if ((millis() - lastPollMs) > 10000) {
          pollHubStatus();
          lastPollMs = millis();
          renderCurrentPage();
        }
      } else if (currentPage == 1) {
        toggleEnglishMode();
      } else if (currentPage == 2) {
        cycleAvatarTheme(1);
      } else if (currentPage == 3) {
        cycleSpeakerTarget(1);
      } else if (currentPage == 4) {
        triggerRobotLook();
      } else if (currentPage == 5) {
        refreshClusterNow();
      } else if (currentPage == 6) {
        cycleRogMusicMode();
      } else if (currentPage == 7) {
        dropFishFood();
        drawAquariumPage();
      } else if (currentPage == 8) {
        drawOverlay("ENERGY", "Refreshing...", C_AMBER);
        pollHubStatus();
        beepTone(1244, 40);
        renderCurrentPage();
      } else {
        beepTone(1000, 30);
        drawOverlay("HOLD M5", "Keep holding to talk", C_CYAN);
        delay(650);
        renderCurrentPage();
      }
    }
    lastPollMs = millis();
    lastInteractionMs = millis();
    return;
  }

  // While in Stage-1 sleep: watch IMU pickup; after 3 min untouched on battery -> Stage-2 True Deep Sleep!
  if (screenSleeping) {
    if (!isUsbPowered() && (millis() - sleepEnteredMs) >= DEEP_SLEEP_AFTER_MS) {
      enterDeepSleep();
      return;
    }
    if (checkImuPickupWake()) {
      wakeScreen();
      renderCurrentPage();
      if ((millis() - lastPollMs) > 10000) {
        pollHubStatus();
        lastPollMs = millis();
        renderCurrentPage();
      }
      return;
    }
    delay(60);
    return;
  }

  // Poll Top Hat Joystick ONLY on Page 4 (ROBOT HEAD) -> zero accidental page/mode flips + saves battery!
  if (currentPage == 4 && joyType != JOY_NONE && (millis() - lastJoyPollMs) >= 35UL) {
    lastJoyPollMs = millis();
    if (readJoystick()) {
      bool btnEdge = (joyBtnDown && !joyBtnPrev);
      joyBtnPrev = joyBtnDown;
      if (joyX != 0 || joyY != 0 || btnEdge) {
        lastInteractionMs = millis();
      }
      if (btnEdge) {
        robotYaw = 0;
        robotPitch = 25;
        robotDirty = false;
        renderCurrentPage();
        sendRobotHeadMove(robotYaw, robotPitch, 180);
        lastJoyMoveMs = millis();
      } else if (joyX != 0 || joyY != 0) {
        robotYaw = constrain(robotYaw - (joyX / 11), -90, 90);
        robotPitch = constrain(robotPitch + (joyY / 15), 8, 80);
        robotDirty = true;
        renderCurrentPage();
      }
      if (robotDirty && (millis() - lastJoyMoveMs) >= 140UL) {
        lastJoyMoveMs = millis();
        robotDirty = false;
        sendRobotHeadMove(robotYaw, robotPitch, 190);
      }
    }
  }

  // Cyber Aquarium 30 FPS smooth animation loop on Page 7
  if (currentPage == 7 && (millis() - lastAqFrameMs) >= 33UL) {
    lastAqFrameMs = millis();
    stepAquarium();
    drawAquariumPage();
  }

  // Smart Auto-Sleep:
  //   - On battery: auto-sleep after 25s of inactivity
  //   - On USB at night (23:00-07:00): auto-sleep after 30s (or 3 min on Aquarium page so you can enjoy it!)
  bool onUsb = isUsbPowered();
  unsigned long idleMs = millis() - lastInteractionMs;
  if (!onUsb && idleMs >= BATT_SLEEP_MS) {
    enterSleep();
    return;
  }
  unsigned long nightLimit = (currentPage == 7) ? 180000UL : NIGHT_SLEEP_MS;
  if (onUsb && isNightTime() && idleMs >= nightLimit) {
    enterSleep();
    return;
  }

  // Auto-reconnect Wi-Fi if dropped
  if (WiFi.status() != WL_CONNECTED && (millis() - lastPollMs) > 15000) {
    connectWiFi();
    pollHubStatus();
    renderCurrentPage();
    lastPollMs = millis();
    return;
  }

  // Poll Hub status: 5s on USB, 10s on battery (saves radio TX bursts while awake)
  unsigned long pollInterval = onUsb ? 5000UL : 10000UL;
  if ((millis() - lastPollMs) >= pollInterval) {
    lastPollMs = millis();
    pollHubStatus();
    if (!screenSleeping) renderCurrentPage();
  }

  // Refresh local battery indicator every 30s
  if ((millis() - lastDrawMs) >= 30000) {
    lastDrawMs = millis();
    renderCurrentPage();
  }

  delay(currentPage == 7 ? 8 : 20);
}
