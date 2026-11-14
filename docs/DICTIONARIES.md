# 日本語入力の辞書とライセンス

AI Linux の日本語入力は **fcitx5 + Mozc**(Debian パッケージ `fcitx5-mozc`)です。
Mozc 本体の辞書に加え、次の追加語彙をユーザー辞書として初期状態で入れています
(`/etc/skel/.config/mozc/user_dictionary.db` → 各ユーザーの `~/.config/mozc/`)。
設定アプリ「Mozc 辞書ツール」から、追加語彙の削除・編集もできます。

| 辞書 | 取り込み量 | ライセンス | 出典 |
|---|---|---|---|
| mozcdic-ut-sudachidict | 固有名詞のみ 57,744語(読み3文字以上・低コストのもの) | Apache-2.0 | SudachiDict (Works Applications) 由来 / https://github.com/utuhiro78/mozcdic-ut-sudachidict |
| mozcdic-ut-place-names | 地名 50,000語(読み5文字以上。全119,293語から固定シードで抽出) | パブリックドメイン(日本郵便は郵便番号データの著作権を主張しない) | 日本郵便 郵便番号データ由来 / https://github.com/utuhiro78/mozcdic-ut-place-names |
| Mozc 本体辞書 | (Debian の mozc-data) | BSD-3-Clause 他(各辞書の表示は `/usr/share/doc/mozc-data/copyright`) | https://github.com/google/mozc |

生成スクリプト `tools/gen-mozc-data.py` / 取得スクリプト `scripts/fetch-dicts.sh`。

## 入れなかった辞書と理由
- **mozcdic-ut-neologd**: Apache-2.0 だが、はてなキーワード・日本郵便・駅名データ・人名データ等の
  追加の帰属表示が必要で、辞書の質もノイズが多いため見送り。
- **mozcdic-ut-personal-names**: 人名は誤変換の原因になりやすく、候補順位を乱すため見送り。

## 方針(なぜユーザー辞書か)
Mozc 本体の辞書を作り直す(UT辞書のマージ・品詞ID対応)には Mozc 全体の再ビルドが必要で、
ISOの再現性・メンテナンス負荷が大きくなります。そこで「Mozc 本体にまだ無い語」だけを
ユーザー辞書に入れる方式にしました。ユーザー辞書の語は上位に出やすいので、
短い読み・コストの高い語は入れていません。30文の回帰テストでは、辞書の有無で既存の変換結果は変わりませんでした。

## 変換精度テスト
`tools/mozc-run-testset.py` は 16 文(`tools/mozc-testset.tsv`)で Mozc の第1候補を検証します。
素の Mozc 11/16 → 追加辞書あり 12/16(石巻市泉町が直る)。残りの間違い(制度/精度、感じ/漢字、橋/箸)は
文脈が必要な同音異義語で、**AI入力支援**(Super+J)が候補として直します(文脈つきで 16 文中 13 文が候補の上位2つに入る)。
