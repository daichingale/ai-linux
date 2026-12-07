# 部品更新の署名鍵(運用メモ)

- 指紋: `6A9477ABDF09118DBCAC83D37793BBA3A70A6217`
- 公開鍵: `live/config/includes.chroot_after_packages/usr/share/keyrings/ai-linux-release.gpg`(= `/workspace/ai-linux-keys/pub.gpg`)
- 秘密鍵: `/workspace/ai-linux-keys/gnupg`(git の外、フォルダは 0700)。**git にも GitHub にも上げない。**
- 失効証明書: `/workspace/ai-linux-keys/gnupg/openpgp-revocs.d/6A9477ABDF09118DBCAC83D37793BBA3A70A6217.rev`(鍵作成時に自動生成、0600)。
  別の場所(USB メモリ等、ネットにつながらない所)にも 1 部コピーしておく。

## v1.1 で鍵を作り直さない理由
v1.0 の ISO は上の公開鍵だけを信用する。鍵を替えると v1.0 の利用者は更新を受け取れなくなる。

## 鍵が漏れた・漏れた疑いがあるとき
1. すぐに更新の公開を止める(daichingale/ai-linux-updates の latest リリースを下書きに戻すか削除)。
2. 新しい鍵を作る:
   `GNUPGHOME=/workspace/ai-linux-keys/gnupg-new gpg --quick-gen-key "AI-Linux Release <none>" ed25519 sign 2y`
3. 新しい公開鍵を `usr/share/keyrings/ai-linux-release.gpg` に入れた ISO を作り直して配る(古い ISO は新しい束を受け付けない = 安全側に倒れる)。
4. 古い鍵の失効証明書を取り込んで失効した公開鍵を公開しておく:
   `GNUPGHOME=/workspace/ai-linux-keys/gnupg gpg --import openpgp-revocs.d/<指紋>.rev`
   (取り込む前に、.rev ファイル先頭の `:` 1 文字を消す必要がある)
   `gpg --export --armor <指紋> > revoked-ai-linux-release.asc` を updates リポジトリに置く。
5. 束には `valid_until`(既定 120 日)があるので、漏れた鍵で作られた古い束も期限が来れば受け付けなくなる(1.1.0 以降)。

## 束の作り方
`./scripts/make-update-bundle.sh <版> cache/channel/<版>`(`VALID_UNTIL=YYYY-MM-DD` で期限を変えられる)。
