# --- LED 点灯デモ（Pico 2 W のオンボード LED は "LED" という仮想ピン名で扱う） ---
from machine import Pin  # GPIO制御用のクラス
from time import sleep   # ウェイト用

led_pin = Pin("LED", Pin.OUT)  # Pico 2 W は CYW43 経由のLED。数値GPIOじゃなく "LED" を使う
led_pin.value(1)               # とりあえず点灯（この後のOLED描画ループではLEDは触ってないので点きっぱなし）

# --- SPI と OLED（SH1107/128x64/1.3インチ）を使う準備 ---
from machine import Pin, SPI
import framebuf
import time

# OLED 側の配線に合わせて GPIO 番号を定義（SPI1 を使用）
DC   = 8    # データ/コマンド切替ピン（1=データ、0=コマンド）
RST  = 12   # リセットピン（低→高で初期化）
MOSI = 11   # SPI1 の MOSI
SCK  = 10   # SPI1 の SCK
CS   = 9    # チップセレクト（有効時に Low にする）


class OLED_1inch3(framebuf.FrameBuffer):
    """
    1.3インチ 128x64 SH1107 を SPI で制御する簡易ドライバ。
    FrameBuffer を継承して、.pixel(), .line(), .rect(), .text() などの描画APIをそのまま使える。
    """

    def __init__(self):
        # 画面サイズ（SH1107 128x64）
        self.width  = 128
        self.height = 64

        # 画面の上下反転（0 または 180）。座標系の向きを簡易的に切り替える用
        self.rotate = 180

        # GPIO 初期化
        self.cs  = Pin(CS,  Pin.OUT)   # CS（アクティブ Low）
        self.rst = Pin(RST, Pin.OUT)   # ハードリセット

        self.cs(1)                      # アイドル時は非選択（High）
        # SPI1 を初期化。以下の3行は最終行の設定で上書きされる（実質最後の1回でOK）
#         self.spi = SPI(1)                                                   # デフォルトで生成
#         self.spi = SPI(1,  2_000_000)                                       # 2MHz（お試し）
        self.spi = SPI(1, 20_000_000, polarity=0, phase=0,                 # 20MHz, CPOL=0, CPHA=0
                       sck=Pin(SCK), mosi=Pin(MOSI), miso=None)             # SH1107 は MISO 不要
        self.dc  = Pin(DC, Pin.OUT)    # D/C#（データ/コマンド切替）
        self.dc(1)

        # フレームバッファを1bpp（白黒）で確保。MONO_HMSB は SH1107 と相性がよいモード
        self.buffer = bytearray(self.height * self.width // 8)  # 128*64/8 = 1024 バイト
        super().__init__(self.buffer, self.width, self.height, framebuf.MONO_HMSB)

        # OLED 初期化シーケンス実行
        self.init_display()

        # お好み色（白/黒）。※このドライバは 1bpp なので 0 or 1 を使うが、
        # 便宜的に 0xffff（白）, 0x0000（黒）を定数にしている。
        self.white = 0xffff
        self.black = 0x0000  # NOTE: "black" のタイポだが、元コードを尊重してそのままにしてある

    # --- 下位I/F（コマンド送信） ---
    def write_cmd(self, cmd):
        self.cs(1)
        self.dc(0)               # コマンドモード
        self.cs(0)
        self.spi.write(bytearray([cmd]))
        self.cs(1)

    # --- 下位I/F（データ送信） ---
    def write_data(self, buf):
        self.cs(1)
        self.dc(1)               # データモード
        self.cs(0)
        # buf は int（1バイト）想定で来るので bytearray に包んで送る
        self.spi.write(bytearray([buf]))
        self.cs(1)

    # --- OLED 初期化（SH1107用のレジスタ設定） ---
    def init_display(self):
        """Initialize display"""
        # ハードリセット（データシートの最小パルス幅より十分に長め）
        self.rst(1); time.sleep(0.001)
        self.rst(0); time.sleep(0.01)
        self.rst(1)

        # 以降、SH1107 の初期化コマンド群（電源OFF、アドレッシング、コントラスト等）
        self.write_cmd(0xAE)   # Display OFF

        self.write_cmd(0x00)   # Lower column address
        self.write_cmd(0x10)   # Higher column address
        self.write_cmd(0xB0)   # Page address base（以降は show() 内で都度設定）

        self.write_cmd(0xDC)   # Display start line
        self.write_cmd(0x00)

        self.write_cmd(0x81)   # Contrast control
        self.write_cmd(0x6F)   # コントラスト値（お好みで）

        self.write_cmd(0x21)   # Memory addressing mode（0x20/0x21）

        # 画面の左右反転（セグメントの向き）
        if self.rotate == 0:
            self.write_cmd(0xA0)  # 正常
        elif self.rotate == 180:
            self.write_cmd(0xA1)  # 反転

        self.write_cmd(0xC0)   # COM スキャン方向
        self.write_cmd(0xA4)   # 全点灯解除（A5が全点灯）

        self.write_cmd(0xA6)   # ノーマル表示（A7で反転）
        self.write_cmd(0xA8)   # Multiplex ratio
        self.write_cmd(0x3F)   # 1/64 Duty

        self.write_cmd(0xD3)   # Display offset
        self.write_cmd(0x60)

        self.write_cmd(0xD5)   # Oscillation division
        self.write_cmd(0x41)

        self.write_cmd(0xD9)   # Pre-charge period
        self.write_cmd(0x22)

        self.write_cmd(0xDB)   # VCOMH
        self.write_cmd(0x35)

        self.write_cmd(0xAD)   # Charge pump enable
        self.write_cmd(0x8A)   # DC-DC enable (a=0:disable; a=1:enable)

        self.write_cmd(0xAF)   # Display ON

    # --- バッファ内容を画面に反映（転送） ---
    def show(self):
        """
        SH1107 は 128x64 だが、ここでは「列ごと」に 16 バイト（= 128/8）を送る方式。
        ループ変数 'page' は一般的な "ページ(8px単位の行)" の意味ではなく、
        実質「列インデックス」として使っている点がミソ。
        """
        self.write_cmd(0xB0)  # Page base の再設定（以降、列ごとにカラムをセット）
        mv = memoryview(self.buffer) 
        for page in range(0, 64):   # 64 列ぶん繰り返し
            # 回転設定に応じて左→右 or 右→左へ送る列を切り替える
            if self.rotate == 0:
                self.column = 63 - page
            elif self.rotate == 180:
                self.column = page

            # カラム（列）アドレスの下位/上位ニブルをセット
            self.write_cmd(0x00 + (self.column & 0x0F))     # Lower nibble
            self.write_cmd(0x10 + (self.column >> 4))       # Higher nibble
            
            start = page * 16
            end   = start + 16

            self.cs(1)
            self.dc(1)                       # データモード
            self.cs(0)
            self.spi.write(mv[start:end])    # 16バイトまとめて送信
            self.cs(1)


# --- お試し描画・ボタン読み取りのデモ ---
if __name__ == '__main__':

    OLED = OLED_1inch3()

    # 画面初期化（真っ黒にして反映）
    OLED.fill(0x0000)
    OLED.show()

    # 枠線の描画（白い長方形の枠）
    OLED.rect(0, 0, 128, 64, OLED.white); time.sleep(0.5); OLED.show()

    # いくつか四角や塗りつぶしで描画テスト
    OLED.rect(10, 22, 20, 20, OLED.white); time.sleep(0.5); OLED.show()
    OLED.fill_rect(40, 22, 20, 20, OLED.white); time.sleep(0.5); OLED.show()
    OLED.rect(70, 22, 20, 20, OLED.white); time.sleep(0.5); OLED.show()
    OLED.fill_rect(100, 22, 20, 20, OLED.white); time.sleep(0.5); OLED.show()

    time.sleep(1)

    # 直線を何本か描いて表示（書く→show で反映）
    OLED.fill(0x0000)
    OLED.line(0, 0, 5,   64, OLED.white);  OLED.show(); time.sleep(0.01)
    OLED.line(0, 0, 20,  64, OLED.white);  OLED.show(); time.sleep(0.01)
    OLED.line(0, 0, 35,  64, OLED.white);  OLED.show(); time.sleep(0.01)
    OLED.line(0, 0, 65,  64, OLED.white);  OLED.show(); time.sleep(0.01)
    OLED.line(0, 0, 95,  64, OLED.white);  OLED.show(); time.sleep(0.01)
    OLED.line(0, 0, 125, 64, OLED.white);  OLED.show(); time.sleep(0.01)
    OLED.line(0, 0, 125, 41, OLED.white);  OLED.show(); time.sleep(0.1)
    OLED.line(0, 0, 125, 21, OLED.white);  OLED.show(); time.sleep(0.01)
    OLED.line(0, 0, 125, 3,  OLED.white);  OLED.show(); time.sleep(0.01)

    OLED.line(127, 1, 125, 64, OLED.white); OLED.show(); time.sleep(0.01)
    OLED.line(127, 1, 110, 64, OLED.white); OLED.show(); time.sleep(0.01)
    OLED.line(127, 1, 95,  64, OLED.white); OLED.show(); time.sleep(0.01)
    OLED.line(127, 1, 65,  64, OLED.white); OLED.show(); time.sleep(0.01)
    OLED.line(127, 1, 35,  64, OLED.white); OLED.show(); time.sleep(0.01)
    OLED.line(127, 1, 1,   64, OLED.white); OLED.show(); time.sleep(0.01)
    OLED.line(127, 1, 1,   44, OLED.white); OLED.show(); time.sleep(0.01)
    OLED.line(127, 1, 1,   24, OLED.white); OLED.show(); time.sleep(0.01)
    OLED.line(127, 1, 1,   3,  OLED.white); OLED.show(); time.sleep(1)

    # 文字描画（text は 8x8 等幅フォント）
    OLED.fill(0x0000)
    OLED.text("128 x 64 Pixels", 1, 10, OLED.white)
    OLED.text("Pico-OLED-1.3",   1, 27, OLED.white)
    OLED.text("SH1107",          1, 44, OLED.white)
    OLED.show()

    time.sleep(1)
    OLED.fill(0x0000)

    # キー入力（内部プルアップ使用。押すと 0, 離すと 1）
    keyA = Pin(15, Pin.IN, Pin.PULL_UP)  # 物理ボタンAの入力ピン
    keyB = Pin(17, Pin.IN, Pin.PULL_UP)  # 物理ボタンBの入力ピン

    print('rotate')
    print(OLED.rotate)

    # ボタン状態に応じて画面上下の帯を塗りつぶし表示
    while True:
        keya_value = keyA.value()
        keyb_value = keyB.value()

        if keya_value == 0:  # A が押された
            if OLED.rotate == 0:
                OLED.fill_rect(0, 0,   64, 20, OLED.white)
            else:
                OLED.fill_rect(0, 44, 128, 20, OLED.white)
            print("A")
        else:  # A が離された
            if OLED.rotate == 0:
                OLED.fill_rect(0, 0,   128, 20, OLED.black)  # NOTE: black=黒
            else:
                OLED.fill_rect(0, 44, 128, 20, OLED.black)

        if keyb_value == 0:  # B が押された
            if OLED.rotate == 0:
                OLED.fill_rect(0, 44, 128, 20, OLED.white)
            else:
                OLED.fill_rect(0, 0,  128, 20, OLED.white)
            print("B")
        else:  # B が離された
            if OLED.rotate == 0:
                OLED.fill_rect(0, 44, 128, 20, OLED.black)
            else:
                OLED.fill_rect(0, 0,  128, 20, OLED.black)

        # 中央帯にメッセージ（白地に黒文字）
        OLED.fill_rect(0, 22, 128, 20, OLED.white)
        OLED.text("PRESS THE BUTTON", 0, 28, OLED.black)

        # バッファ内容を転送して画面更新
        OLED.show()
        time.sleep(0.01)

    # ここには到達しないが、最後に全白にする例
    time.sleep(1)
    OLED.fill(0xFFFF)


# --- 参考：LED をトグルするだけのループ（今回は未使用） ---
# while True:
#     led_pin.toggle()
#     sleep(0.2)
