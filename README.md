# パルワールド UID パルエディター

Palworld 1.0 の専用サーバーセーブから、選択したユーザーが所有するパルだけを表示・編集する Windows 用ツールです。XAML/WPF GUI、診断CLI、自動バックアップ、安全なJSON入出力、パル一括複製・一括削除を同梱しています。

- ツール: `2.3.3`
- 検証済み専用サーバー: Steam build `24181105`
- カタログ: `palworld-1.0-steam-build-24181105`
- 例示UID: `UID01234567000000000000000000000000`（実際はGUIでユーザーを選択）

> [!CAUTION]
> 保存するときは必ず PalServer を停止してください。サーバー起動中またはプロセス確認不能時は、GUIの保存を拒否します。本ツールは非公式です。編集前のバックアップを別ドライブにも保管してください。

## 主な機能

- `PlM` / Oodle 形式の `Level.sav` を展開してGVASを解析
- `Int64Property` を signed 64-bit little-endian、`UInt64Property` を unsigned 64-bit little-endian として読み書き
- 対応可能な未知propertyをopaque bytesのまま保持し、無変更round-tripで破壊しない
- PalServerフォルダーからワールドを選択し、`Players` と `Level.sav` からユーザーを選択
- Party、PalBox、明示所有パルを抽出し、同じ `PalInstanceId` のCharacterMap／ContainerSlot／BaseWorker参照を1体へ統合
- パル名、CharacterID、レベル、経験値、現在HP、性別、IV、濃縮、ソウル、覚醒、親密度、パッシブ、装備技、習得済み技、全13種類の作業適性を編集
- 最大HP、攻撃、防御、作業速度はゲーム計算値として閲覧
- アイコン付きパル一覧と、パルIDを押して開く通常個体289形態の種類選択画面
- パッシブ、装備技、習得済み技を、検索・複数選択・並べ替え対応の選択画面から編集
- 装備技／習得済み技は、監査済み汎用技105件と選択種族のPAK learnsetだけを候補化。固有技を他種族へ漏らさない
- パッシブはゲーム上表示可能な115件だけを候補化し、通常／限定／希少／世界樹／突然変異の付与元を表示
- 拠点・牧場・移動・戦闘の用途別パッシブを、選択中の1体へワンクリックで適用。戦闘用はPal本体の9属性をカタログから検知
- 選択パルを1～100体の範囲で指定し、パルボックスの空きスロットへ原子的に一括複製（上限は設定変更可能）
- 編集可能な所有パルを最大100体選び、CharacterMap／ContainerSlot／Guild handleを原子的に一括削除
- 数値入力はキー入力と貼り付けの時点で上限を適用し、保存前のバックエンド検証でも再確認
- JSONエクスポート／インポート。InstanceId、owner、container/slot、Level/Player/入力JSONのSHA-256を照合
- 読み込み前と保存前に検証付き自動バックアップ
- 一時ファイルを再解析し、対象外パル不変を確認してから原子的に置換
- 全処理共通の回転ローディング表示、処理内容、経過秒数を表示。Windowsのアニメーション無効設定にも追従
- GUI表示用JSONから重複カタログ詳細を省く高速読込。保存前は従来どおり完全dry-run・SHA照合・バックアップを実行

ロード性能の参考値（同一PC、実セーブの隔離コピー、所有パル198体）は、v2.3.2の約13.90秒からv2.3.3の3回中央値4.56秒へ約67%短縮しました。表示用JSONは約34.68MBから約1.20MBへ縮小しています。保存時の完全検証は省略していません。

## XAML/WPF GUI

GUIはWindowsのライト／ダーク／ハイコントラスト設定に追従します。画面全体のスクロールを廃止し、次の5タブと一覧ページ切替で操作します。

ユーザー、ワールド、場所、性別、作業適性は、閉じた選択欄と展開項目の両方をテーマ色へ統一しています。編集タブは選択状態を含む専用テンプレートを使うため、ダークテーマで白背景と白文字が重なりません。パル／スキル選択画面の外周、ツールチップ、スキル一覧も同じテーマ色で描画します。ユーザー名は太字の1行表示とし、省略された場合はマウスを重ねると名前・レベル・ギルド・UIDの全文を確認できます。

1. `基本`
2. `成長・強化`
3. `スキル`
4. `作業・所有`
5. `差分・ログ`

一覧は1ページ8体、パル選択画面は1ページ6体です。ページ切替式のため、一覧に常時表示されるスクロールバーはありません。パル画像と名前は別Grid列に置き、重ならないよう固定余白を確保しています。未対応wrapperや推定データは入力欄を読取専用にします。

パルIDの変更候補は、PAKの図鑑情報から得た303形態のうち、油田・塔・クエスト・召喚専用の14 CharacterIDをmanifestで明示除外した289形態です。現在のセーブにアルファ／ボス／将来版の特殊IDがある場合、その現在値だけは完全な表記のまま保持して表示しますが、他の特殊形態を新規候補へ混ぜません。

スキル選択画面では名前／ID／説明を検索でき、属性、威力、CT、レベル習得、タマゴ技、汎用技、パッシブの付与元区分を表示します。カタログにない既存IDや現在種族の候補外にある既存技は勝手に削除・変換せず保持します。新規追加は、現在のCharacterIDに対して使用可能と監査できた候補だけです。

### 最強化

`最強化（安全な全習得）` は、選択中の編集可能な1体だけに次をステージします。

- レベル80
- 累積経験値 `144,829,235`
- HP／近接／攻撃／防御IVを100
- 濃縮ランク5
- HP／攻撃／防御／作業速度ソウルを20
- 覚醒を有効化
- 親密度を有効ランク10の `200,000` へ。既にそれ以上なら減らさず保持
- 現在HPを計算可能なゲーム最大HPへ
- 既存の装備技・習得技を保持。種族外の固有技や `Weapon_Use` などの装備専用技は装備欄だけに残し、習得済み欄へ誤追加しない
- build 24181105で明示監査した汎用技105件と、選択種族の正規learnsetを習得済みに追加
- 火おこし、水やり、種まき、発電、手作業、採集、伐採、採掘、原油抽出、製薬、冷却、運搬、牧場の全13作業適性を10

全375技を無条件で追加すると、人間用、ボス専用、Partner Skill、内部アクションまで混入します。そのため汎用追加はmanifestの明示allowlistだけを使用し、将来追加されたIDは再監査されるまで自動採用しません。種族固有技はその種族のlearnsetから追加します。パッシブと装備3技は役割により最強構成が異なるため、既存構成を勝手に置き換えません。

最強化の計算結果は、画面へ反映する前に選択中の1体だけを保存側ロジックでdry-runします。1体でも検証に失敗した場合は画面モデルを置き換えません。この読み取り専用の事前検証では追加バックアップを作らず、通常の全パル保存時は従来どおり全件検証とバックアップを行います。セーブに覚醒wrapperがない未変更パルは、画面往復だけで `awakening=false` を新規作成しません。

新規に作る習得済み技リストは最大512件です。将来版セーブに既に513件以上ある場合、完全に同じ内容のままなら保持できますが、過大リストの編集は拒否します。

### 用途別パッシブ最適化

4つの最適化ボタンは、選択中の編集可能な1体についてパッシブ4枠を次の順序で全置換します。結果はすぐセーブへ書かず画面上の未保存変更として反映し、反映前にその1体だけを保存側ロジックでdry-runします。パッシブ変更により最大HPが下がる場合は、現在HPも新しい最大HP以下へ同時に調整するため、保存時の最大HP超過を残しません。

- 拠点: `超絶技巧 / 希少 / 職人気質 / まじめ`。build 24181105で自己へ発動する効果の合計は作業速度+165%、攻撃+15%
- 牧場: `ワーカーホリック / ダイエットマスター / ポジティブ思考 / 小食`。SAN減少耐性+25%、満腹度減少耐性+25%
- 移動: `伝説 / 神速 / 走るのが得意 / すばしこい`。build 24181105実値の合計は移動速度+80%、攻撃+20%、防御+20%
- 戦闘: `鬼神 / 脳筋 / 冷静沈着 / 属性枠`。固定3枠の合計は攻撃+70%、防御+5%、スキルCT短縮30%、作業速度-50%。単発攻撃値だけでなく技の回転も含む継続攻撃を優先します。属性枠は無・炎・水・雷・草・氷・地・闇・竜を検知し、現在buildで一致属性ダメージ+30%となる `聖天 / 炎帝 / 海皇 / 雷帝 / 精霊王 / 氷帝 / 地帝 / 冥王 / 神龍` のいずれかを選択

炎＋雷、闇＋氷、闇＋竜、無＋草の複合属性では、両属性を各+30%できる `永炎 / 魔女 / 侵略者 / 救世主` を優先します。それ以外の複合属性はカタログ上の第1属性を使用します。属性がない内部・特殊フォームは推測せずエラーにして、画面の値を変更しません。

構成はGameWithの[用途別おすすめパッシブ](https://gamewith.jp/palworld/434772)と[パッシブ一覧](https://gamewith.jp/palworld/433960)を参照しています。同ページには正式版と内容が異なる可能性がある旨の注意があり、掲載値のうち `伝説` の移動速度と単属性強化値はインストール済みbuild 24181105の構造化ゲームデータと異なります。本ツールは名前と構成方針を参照し、実際の効果合計・保存検証には同梱カタログの値を使います。

## GUIの使い方

配布フォルダーの `PalworldUIDPalEditorGUI.exe` を起動します。リポジトリ直下の `run_uid_editor.bat` は、v2.3.3配布版を優先して起動し、見つからない場合だけ旧配布版またはソース版へフォールバックします。

1. PalServerを停止します。
2. `PalServerフォルダー` にサーバールートを指定し、`ワールドを検索` を押します。
3. ワールドを選び、`ユーザーを読込` を押します。
4. ユーザーを選び、`所有パルを読込` を押します。
5. 左の一覧からパルを選び、各タブで編集します。
6. 種族変更は `パルIDを選択…` を押し、アイコン一覧から選びます。
7. スキル変更は `スキル` タブの各 `候補から選択…` を押し、検索して追加／削除／並べ替えします。
8. `作業・所有` タブでは、全13作業適性をそれぞれ0～10から選択できます。
9. 必要なら用途別パッシブ最適化、`最強化`、`パルを一括複製…`、`パルを一括削除…` を使います。複製・削除とも全件を1回の事前検証・1回の保存で処理します。最強化は全13作業適性も10にします。
10. `差分・ログ` または下部の保存ボタンで事前検証差分を確認します。
11. 最終確認ダイアログで内容を確認して保存します。

読み込みは自動バックアップを作ります。保存はさらに、事前検証→日本語差分→確認→保存前バックアップ→一時ファイル検証→置換の順で実行します。事前検証後に `Level.sav`、対象 `Players/<UID>.sav`、入力JSONのいずれかが変わった場合は保存しません。一括複製は、事前検証で発行した全InstanceId・コンテナ・スロットを本保存結果と順番まで照合します。一括削除は、選択したInstanceIdと削除計画SHAを照合し、CharacterMap／ContainerSlot／Guild handleの3参照を一緒に削除します。途中の1体でも失敗した場合はバッチ全体を破棄します。画面に未保存の編集がある場合は、その編集の消失を防ぐため先に保存するよう案内します。

## サーバー更新BAT

PalServerルートに次の2ファイルがあります。

```text
C:\Program Files (x86)\Steam\steamapps\common\PalServer\Update-PalServer.bat
C:\Program Files (x86)\Steam\steamapps\common\PalServer\Update-PalServer.ps1
```

通常は `Update-PalServer.bat` をダブルクリックします。SteamCMDの公式形式
`+login anonymous +app_update 2394010 validate` を使用し、停止確認、更新前バックアップ、終了コード、成功出力、本体存在を確認します。更新失敗時は元々動いていたサーバー／ポータルの再起動を試みます。

ヘルプと非破壊確認:

```powershell
.\Update-PalServer.bat -Help
.\Update-PalServer.bat -DryRun
```

`-DryRun` はサーバー停止、バックアップ作成、SteamCMDダウンロード、更新を行いません。

## CLI

ソース版:

```powershell
cd "C:\Program Files (x86)\Steam\steamapps\common\PalServer\PalworldUIDPalEditor"
$env:PYTHONPATH = "$PWD\src;$PWD\src\palsav"
py -3.13 main.py --help
```

配布版では `PalworldUIDPalEditor.exe` の後ろに同じ引数を指定します。

### ワールド／ユーザー／カタログ

```powershell
py -3.13 main.py list-worlds --server-root "C:\Program Files (x86)\Steam\steamapps\common\PalServer"
py -3.13 main.py list-users --save "D:\PalServer\Pal\Saved\SaveGames\0\WORLD_ID\Level.sav"
py -3.13 main.py catalog-status --server-root "C:\Program Files (x86)\Steam\steamapps\common\PalServer"
```

### 解析とUID検索

```powershell
py -3.13 main.py scan --save "D:\PalServer\Pal\Saved\SaveGames\0\WORLD_ID\Level.sav"
py -3.13 main.py find-player --save "D:\PalServer\Pal\Saved\SaveGames\0\WORLD_ID\Level.sav" --uid "UID01234567000000000000000000000000"
py -3.13 main.py list-pals --save "D:\PalServer\Pal\Saved\SaveGames\0\WORLD_ID\Level.sav" --uid "UID01234567000000000000000000000000"
```

`scan` は主要キー、保存形式、圧縮前後サイズ、Int64/UInt64、opaque property、GVAS byte-identical round-trip、再解析結果を表示します。

### JSON

```powershell
py -3.13 main.py export-pals --save "D:\PalServer\Pal\Saved\SaveGames\0\WORLD_ID\Level.sav" --uid "UID01234567000000000000000000000000" --out pals.json
py -3.13 main.py import-pals --save "D:\PalServer\Pal\Saved\SaveGames\0\WORLD_ID\Level.sav" --uid "UID01234567000000000000000000000000" --in pals.json --dry-run
py -3.13 main.py import-pals --save "D:\PalServer\Pal\Saved\SaveGames\0\WORLD_ID\Level.sav" --uid "UID01234567000000000000000000000000" --in pals.json
```

最強化JSONの生成:

```powershell
py -3.13 main.py maximize-json --in pals.json --out pals-max.json --instance-id "PAL_INSTANCE_ID"
```

用途別パッシブ最適化JSONの生成（`base` / `farm` / `movement` / `combat`）:

```powershell
py -3.13 main.py optimize-passives-json --profile combat --in pals.json --out pals-combat.json --instance-id "PAL_INSTANCE_ID"
```

CLIの `--yes` は自動適用用です。誤適用防止のため、直前の `--dry-run --json` が返したLevel SHA、Player SHA、入力JSON SHAをすべて指定しなければ拒否します。通常利用は確認入力付きの上記手順を推奨します。`--force-server-running` はライブ競合の危険があるため使用しないでください。

### パル一括複製

まずdry-runで複製計画を確認します。`--count` は既定1、既定上限100です。

```powershell
py -3.13 main.py duplicate-pal --save "D:\PalServer\Pal\Saved\SaveGames\0\WORLD_ID\Level.sav" --uid "UID01234567000000000000000000000000" --instance-id "PAL_INSTANCE_ID" --count 5 --dry-run --json
```

自動適用する場合は、同じdry-runが返したLevel SHA、Player SHA、`duplicate_plan_sha256`と5個すべての`new_instance_id`を指定します。`new_instance_id`はdry-runの`duplicates`と同じ順序で、`--new-instance-id`を5回繰り返してください。

```powershell
py -3.13 main.py duplicate-pal `
  --save "D:\PalServer\Pal\Saved\SaveGames\0\WORLD_ID\Level.sav" `
  --uid "UID01234567000000000000000000000000" `
  --instance-id "PAL_INSTANCE_ID" --count 5 --yes --json `
  --expected-source-sha256 "DRY_RUN_LEVEL_SHA256" `
  --expected-player-sha256 "DRY_RUN_PLAYER_SHA256" `
  --expected-plan-sha256 "DRY_RUN_DUPLICATE_PLAN_SHA256" `
  --new-instance-id "DRY_RUN_NEW_INSTANCE_ID_1" `
  --new-instance-id "DRY_RUN_NEW_INSTANCE_ID_2" `
  --new-instance-id "DRY_RUN_NEW_INSTANCE_ID_3" `
  --new-instance-id "DRY_RUN_NEW_INSTANCE_ID_4" `
  --new-instance-id "DRY_RUN_NEW_INSTANCE_ID_5"
```

SHAまたはIDが1つでも一致しない場合は保存を拒否します。通常はこの固定処理をGUIが自動で行うため、CLIでの`--yes`は自動化用途だけにしてください。

### パル一括削除

GUIの `パルを一括削除…` では、検索・場所フィルター・ページ切替を使い、最初は0体選択の状態から対象を選びます。最終確認は既定で「いいえ」です。Partyや拠点配置中のパルも、配置解除ではなくセーブデータから削除されます。保存前に完全バックアップを作成し、削除後は選択した全InstanceIdが消えたことを再読込確認します。

CLIでは `delete-pals` に `--instance-id` を対象数だけ指定します。dry-runが返すLevel SHA、Player SHA、`delete_plan_sha256`を本保存へ渡さない限り適用できません。

## 値検証

既定上限は [uid_pal_editor_config.json](uid_pal_editor_config.json) で確認できます。

- Level: 1～80。経験値表と設定上限の両方に収まること
- EXP: 選択レベルの累積経験値範囲内
- IV: 0～100
- 濃縮: 1～5
- 各ソウル: 0～20
- 全13作業適性: 0～10（最強化では全項目を10）
- 一括複製数: 1～100（`max_duplicate_count`で最大960まで変更可能。実際の空きパルボックス数も超えられません）
- 一括削除数: 1～100（`max_duplicate_count`と同じ安全上限を使用）
- パッシブ: 最大4件。新規追加はPAKで表示可能な115件だけ
- 装備技: 最大3件。新規追加は選択種族のPAK learnset＋manifest監査済み汎用技だけ
- 習得済み技: 新規編集は最大512件
- HP等: 0未満を拒否。現在HPは計算可能な最大HP以下
- 未知Character／Passive／Active ID: 既存値は非破壊保持。新規の未知IDは上級者設定を有効にした場合だけ許可
- カタログ既知でも現在種族に非対応の固有技、非表示の内部パッシブ: 上級者設定でも新規追加を拒否
- 負の既存親密度や現行上限を超える将来値: 完全な無変更ならwrapperを保持。新規の危険値は拒否
- 不明構造、推定所有、対応外wrapper: 読取専用

GUIの整数欄は上限値そのものを入力できますが、それを超えたキー入力・貼り付けは上限値へ戻します。現在HPは小数第3位までです。空欄は入力途中だけ許可し、保存前には必ず数値として再検証します。将来版セーブにある既存の上限超過値は、画面を開いただけでは切り詰めず、未変更round-tripで保持します。

設定の真偽値はJSON booleanの `true` / `false` だけを受け付けます。文字列の `"false"` は拒否します。

## バックアップと復元

バックアップ先:

```text
WORLD_FOLDER/tool_backups/YYYY-MM-DD_HH-mm-ss/
```

存在する `Level.sav`、`LevelMeta.sav`、`WorldOption.sav`、`Players` 全体をコピーし、相対パス、サイズ、SHA-256を照合します。同じ秒に複数回作る場合は `_01` のような接尾辞が付きます。

復元手順:

1. PalServerとエディターを終了します。
2. 現在の `Level.sav`、`LevelMeta.sav`、`WorldOption.sav`、`Players` を別フォルダーへ退避します。削除しないでください。
3. 1つの `tool_backups/<時刻>/` の中身をワールドフォルダーへコピーします。
4. 異なる時刻のバックアップを混ぜないでください。
5. ファイルが揃ったことを確認してサーバーを起動します。

## 対応状況と検証

2026-07-17に次を確認しています。

- 専用サーバー build `24181105`、depot manifest `959286178212427927`
- `Pal-WindowsServer.pak` SHA-256 `64786fb0abe7535f1da5821df8dd8da9cb36c2f0f2e76bbb3d3c720841a6ae3a`
- 公式パル総数287、通常変更候補289形態、Pal形式CharacterID 753件、全保存用CharacterID 1,123件
- Passive 1,905件（新規選択可能115件）、有効Active Skill 375件（汎用105件＋種族別learnset）
- learnset 12,883件、レベル経験値100行、親密度14行
- 公開ロスター用アイコン303/303件
- 実PLM/Oodleセーブの `LevelObjectRecoverPartySaveData.Value.PlayerLastUsedTimes.Value` にある `Int64Property` を解析
- 展開後GVASの無変更書き戻しがbyte-identical、再圧縮後の再展開・再解析が成功
- 実セーブ隔離コピーで、作業適性wrapper欠損個体への全13種=10の生成、JSON編集、安全保存、再読込、保存済みレベル／パッシブを保持する複製、原子的一括削除、対象外entry不変を確認
- 実セーブの特殊な装備専用技を持つ個体で、全パルexport→1体最強化→全件import→保存→再読込を確認。特殊技は装備欄に保持、習得済み欄へ誤追加なし、対象外全パルentry不変
- 最終ライブスナップショットでは明示所有258体（PalBox 256、Party 2）を一意抽出。すべて対象UIDと一致し編集可能
- 同ギルドというだけの拠点候補47体は既定一覧から除外。診断設定で表示した場合だけ読取専用
- unit／archive／registry／PAK監査 `623 passed, 1 skipped`
- 実セーブ隔離コピー統合試験 `7 passed`（属性自動戦闘最適化の保存・再読込を含む）
- WPFのライト／ダーク、3画面サイズ、5タブを組み合わせたレイアウト検査30ケースで問題0件。閉じた選択欄17個、選択タブ5個、上限付き数値欄15個を両テーマで全件検査し、「基本」タブの文字コントラスト比はライト13.19:1／ダーク10.28:1。パル／スキル選択画面、一括複製／一括削除ダイアログの外周一致率100%、不要なスクロールバー0、ツールチップ最小コントラスト比13.01:1を確認
- 公開EXEのWPF→PyInstaller処理部UTF-8 JSON通信を検査し、日本語サンプル「メルパカ」、Pal形式CharacterID 753件、通常変更候補289形態を確認

本番の稼働中 `Level.sav` へは書き込み試験を行っていません。

## 既知の制限

- 対応中心はPalworld 1.0のSteam専用サーバーPLM/Oodleセーブです。Game Pass、古い版、MOD独自headerの完全互換は保証しません。
- 最新buildと同梱manifestが不一致なら保存はfail-closedで拒否します。ゲーム更新後はPAK、親密度表、経験値表、技allowlistを再監査してカタログを更新する必要があります。
- 種族別技候補はPAKのレベル／タマゴ習得表と、manifestに固定した汎用技allowlistから生成します。未知CharacterIDでは新規候補を出しません。
- 内部CharacterID 48件は現行PAKに専用アイコンがなく、未知アイコンで表示します。
- MaxHP、Attack、Defense、WorkSpeedは通常個体へ直接書くフィールドではなく、既知式で計算して閲覧します。
- 作業適性wrapperが存在しない個体は、Palworld 1.0の正規構造で全13項目を作成して編集します。濃縮個体も編集できます。未知キー、重複キー、型不一致など既存構造が不正な場合だけ、元データを保持して閲覧専用にします。
- 所有者を証明できないBaseWorkerは閲覧専用です。
- 一括複製先は対象ユーザーのPalBoxだけです。指定数分の空きスロット、対象Player save、既知Guild handle構造が必要です。1回の操作上限は既定100体です。
- 一括削除はCharacterMap／ContainerSlot／Guild handleの対応を厳密に証明できる編集可能パルだけが対象です。Partyや拠点配置中のパルも完全に削除されます。
- opaque fallbackは安全にpayload境界を確定できる形式だけに適用します。未知header layoutやsize不整合は推測せず読み込みを中止します。
- `--force-server-running` ではサーバーとの競合を完全に防げません。

## ソース実行とEXEビルド

必要環境:

- Windows 10/11 x64
- Python 3.13 x64
- .NET 8 SDK以上（WPFのビルド時のみ）
- 同梱 `runtime/palooz.cp313-win_amd64.pyd`

```powershell
py -3.13 -m pip install -r requirements-uid-editor.txt
powershell -ExecutionPolicy Bypass -File .\build_uid_editor.ps1
```

旧版GUIを起動したまま別フォルダーへ作る場合は、既存配布物を上書きしない名前だけを指定します。

```powershell
powershell -ExecutionPolicy Bypass -File .\build_uid_editor.ps1 -DistDirectoryName dist_uid_editor_2.3.3
```

依存関係も導入する場合:

```powershell
powershell -ExecutionPolicy Bypass -File .\build_uid_editor.ps1 -InstallDependencies
```

成果物:

```text
dist_uid_editor_2.3.3/PalworldUIDPalEditor/PalworldUIDPalEditorGUI.exe
dist_uid_editor_2.3.3/PalworldUIDPalEditor/PalworldUIDPalEditor.exe
```

GUIは.NET 8 self-contained / win-x64 / single-file WPFです。Python処理部はPyInstaller one-folderです。`_internal`、設定、README、licensesを含む `PalworldUIDPalEditor` フォルダー全体を配布し、EXEだけを取り出さないでください。

ビルドの最後に、配布先へコピーしたGUIそのものを `--layout-smoke-test` で起動します。30レイアウトケース、実アイコン、全17個の閉じた選択欄、全5個の選択タブ、全15個の上限付き数値欄、パル／スキル選択画面と一括複製／一括削除ダイアログの外周、ツールチップ、結果JSON、PNG画像を検査し、成功時の記録を `build_uid_editor/wpf-layout-smoke.json` に残します。リリースでは画像キャプチャを必須とし、取得不能・不透明領域不足・テーマ検査漏れ・コントラスト不足・不要なスクロールバーがあればビルドを失敗させます。ライト／ダークの主要画面、ユーザー展開一覧、パル／スキル選択画面、ツールチップ、一括複製／一括削除ダイアログの証跡18枚は `build_uid_editor/wpf-layout-evidence/` に保持します。この検査は生成したメモリ内データだけを使い、実際の `Level.sav` は開きません。

テスト:

```powershell
$env:PYTHONPATH = "$PWD\src;$PWD\src\palsav"
py -3.13 -m pytest tests\unit\uid_pal_editor tests\unit\palsav_core -q
```

v2.3.3公開前結果: `633 passed, 1 skipped`（skipはローカルPythonのTk/Tcl表示環境のみ）。WPFはReleaseビルドで警告0・エラー0です。

## ライセンス

ルートは [MIT License](license) です。同梱 `palsav` / `palooz` には別のGPL条件があります。PalEdit v0.12.1由来の参考UI／フォールバック資産の条件は [PalEdit-LICENSE.txt](licenses/PalEdit-LICENSE.txt)、ゲーム由来画像・文字列の注意は [Palworld-Game-Assets-NOTICE.txt](licenses/Palworld-Game-Assets-NOTICE.txt) を確認してください。本ツールはPocketpair公式製品ではありません。

上流:

- [PalworldSaveTools](https://github.com/deafdudecomputers/PalworldSaveTools)
- [palworld-save-tools](https://github.com/oMaN-Rod/palworld-save-tools)
- [Palworld-Pal-Editor](https://github.com/KrisCris/Palworld-Pal-Editor)
- [PalEdit](https://github.com/EternalWraith/PalEdit)
