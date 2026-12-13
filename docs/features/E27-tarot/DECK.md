# E27. Реестр deck-v1

[Схемы и алгоритм](S01-deck.md). Порядок строк — часть алгоритма, индекс с нуля. Корень источника `D:\Python\Balthier\Tarot`. В MVP в приложение переносится только текстовый справочник ID и названий. SHA-256 исходных байтов позволяет проверить будущий импорт. Файлы не копировать в репозиторий на этапе документации. Смена картинки не меняет ID; перестановка или замена карты требует новой версии. Для 0, 5, 6 и 14 соответствие по номеру старшего аркана, а не по описанию файла. В этой колоде 13 — Король, 14 — Королева. Перед выпуском арта сверить все подписи с автором.

| Индекс | ID    | Название            | Исходный PNG                                                         | SHA-256                                                            |
| ------ | ----- | ------------------- | -------------------------------------------------------------------- | ------------------------------------------------------------------ |
| 0      | `M00` | Шут                 | `0 a_highly_detailed_sci_fi_fantasy_illustration_iden_2_batch_2.png` | `0d1f65fa9323e9e9de34bc032e2e67eab223be55b74ddf1e71b1a5fd171bc4ed` |
| 1      | `M01` | Маг                 | `1 THE_MAGICIAN_I_FLYNN_992x1586.png`                                | `5dfda883f7dd74ffe54908741a900d7a1dce47da96b4350bb27161084d0457f5` |
| 2      | `M02` | Верховная Жрица     | `2 THE_HIGH_PRIESTESS_II_ORACLE_992x1586.png`                        | `1378274f57f9dd107a48442e01a9af3c68349a420819d7641bfc1d15551daaf3` |
| 3      | `M03` | Императрица         | `3 THE_EMPRESS_III_typography_corrected.png`                         | `48a5bf8955c6f3070e1655469cfe1f85ff328484adebd03458f81e423d7aec5b` |
| 4      | `M04` | Император           | `4 THE_EMPEROR_IV_typography_matched.png`                            | `6d4c9ce37da888eddba915bdd4c4cddc4452180a800653ca90a0c41aeea02b2e` |
| 5      | `M05` | Иерофант            | `5 a_photorealistic_fantasy_cinematic_scene_identical_7_batch_7.png` | `33a7f7ec8de2ab2f55067831d1d90a112a6bcc323903e2de74b13daf9e12272e` |
| 6      | `M06` | Влюблённые          | `6 a_highly_detailed_identical_scene_and_layout_as_th_8_batch_8.png` | `55e972db408df4b9e8ccdb03706053cb26478aa2edfb5c678db0821719f6bf9c` |
| 7      | `M07` | Колесница           | `7 VII_THE_CHARIOT_manifest_v3.1_992x1586.png`                       | `f47f6a813f6edb7a75220924aa2c97aec12d91c5b436269f1d47df12844c89d8` |
| 8      | `M08` | Сила                | `8 VIII_THE_STRENGTH_manifest_v3.1_992x1586.png`                     | `17b74a4df7732f9e136a303bc9460f210a0963a446c50b280ea3a7d8b75e1be7` |
| 9      | `M09` | Отшельник           | `9 The_Hermit_IX_v1.5_992x1586.png`                                  | `f71cae3f3f023a710756d655c22a481f67d96a215eb045f076e83e41ece31b18` |
| 10     | `M10` | Колесо Фортуны      | `10 Колесо Фортуны_ Цифровая Орбита.png`                             | `fde66c3116990537ccdce5759216461deb0a0932b968d10874d4d5550b9ed24a` |
| 11     | `M11` | Справедливость      | `11 XI_THE_JUSTICE_v1.5_aligned.png`                                 | `8a8a62f8252f036d2c5dd167d34543a24825a986837a7a230bb1e5c7fe200a14` |
| 12     | `M12` | Повешенный          | `12 hanged_local_try.png`                                            | `3400552843e01b0d8a793219b3e741502cfea7441821be3184d63e840389dea0` |
| 13     | `M13` | Смерть              | `13 XIII_THE_DEATH_v3.1_992x1586.png`                                | `33090643f80b2ae080d5bff11fb29ac5ab0e8247b55d13a21244088cfbfae3a6` |
| 14     | `M14` | Умеренность         | `14 Изображение ChatGPT 26 нояб. 2026 г., 16_45_14-3.png`            | `b454d0c0947ffa3831556e673c8b1222f0e30e7ee88ddc64f7bc8e7eb549fb57` |
| 15     | `M15` | Дьявол              | `15 Тёмный киберпанк-аркан_ Дьявол.png`                              | `6f073c22c462ac3053f969564f0d003cb748e78bdc6c44bb26aedc246131cb05` |
| 16     | `M16` | Башня               | `16 THE_TOWER_XVI_992x1586.png`                                      | `c94eff9e93873fb9689a514363bf099dd88fd994cc063d55f84b8e4c5db30e69` |
| 17     | `M17` | Звезда              | `17 Звёздный андроид_ карта XVII.png`                                | `3cbeb3c92c1be9f85c9921b8dabc4ffa5b1856b960afff17c400563748c6483f` |
| 18     | `M18` | Луна                | `18 Лунный киберпанк_ карта Таро XVIII.png`                          | `26fea6a7dfa1fabd1fcb6702a183b172339475b789abaac1712a462d89d52f4e` |
| 19     | `M19` | Солнце              | `19 THE_SUN_XIX_FINAL_STRONG_SHADOW_992x1586.png`                    | `5e64e044b0a539e127f5e22d66890fce638cb0c1598503dda52cdc0e49d9e6de` |
| 20     | `M20` | Суд                 | `20 THE_JUDGEMENT_XX_reference_typography.png`                       | `765ad6f95dd17875cb6d07670b355aede1b3edaf924266430075d29698da87a0` |
| 21     | `M21` | Мир                 | `21 THE_WORLD_XXI_restored_master.png`                               | `c93b33d8a04f5d81fc00475306e1d63c46a0bea7d542cd907791e82c7cab756e` |
| 22     | `C01` | Туз Пентаклей       | `C01THE_ACE_OF_PENTACLES_MAAS_992x1586.png`                          | `43cb0cd4f0655546c0d9031f31c04129ddac2303bb13768a5a3ea90f12117ff2` |
| 23     | `C02` | Двойка Пентаклей    | `C02_THE_TWO_OF_PENTACLES_992x1586.png`                              | `56d97802ac45952baa5c8baf8f9d2bf8abb113c744580ee4a376488ccbea1969` |
| 24     | `C03` | Тройка Пентаклей    | `C03_THE_THREE_OF_PENTACLES_992x1586.png`                            | `869db17ec436195605be83d81b3afdaa2d06ea78c2f8d40676a7c642e213eac6` |
| 25     | `C04` | Четвёрка Пентаклей  | `C04_THE_FOUR_OF_PENTACLES_992x1586.png`                             | `90b8b1bdb8494d4fed526b2645233930b11cedd666201f4b0e8bf6f52d6c5fe4` |
| 26     | `C05` | Пятёрка Пентаклей   | `C05_THE_FIVE_OF_PENTACLES_992x1586.png`                             | `552619be8ce99a8781c03e81cb7e7440eddd14e583098049f546183cae03d43e` |
| 27     | `C06` | Шестёрка Пентаклей  | `C06_THE_SIX_OF_PENTACLES_992x1586.png`                              | `ee369a26c8259ebdcd58393e6009b5fba7b4b5bea7c505b3ee8830b1b77113c7` |
| 28     | `C07` | Семёрка Пентаклей   | `C07_THE_SEVEN_OF_PENTACLES_992x1586.png`                            | `a48e447f7256aaedb415152f6b8d25cde7b35aac0e534c5769a207c13bccbd1c` |
| 29     | `C08` | Восьмёрка Пентаклей | `C08_THE_EIGHT_OF_PENTACLES_992x1586.png`                            | `87aa6e958dd646bb7b3cbec9a33b06bfcfbbda9004ac750846127c023f8dde54` |
| 30     | `C09` | Девятка Пентаклей   | `C09_THE_NINE_OF_PENTACLES_992x1586.png`                             | `6880bee40adfbcdc6822ea61266e1622f6abda01bde752dca906366cfa1adc2e` |
| 31     | `C10` | Десятка Пентаклей   | `C10_THE_TEN_OF_PENTACLES_992x1586.png`                              | `dd063db34130c5826b389315a51ea45eff57d4168031c2da4ac44f1360386524` |
| 32     | `C11` | Паж Пентаклей       | `C11THE_PAGE_OF_PENTACLES.png`                                       | `d62e7086a0e8bfb032a657efe047c96c02820a507ca0eb0b51e96ca12b58fe4b` |
| 33     | `C12` | Рыцарь Пентаклей    | `C12THE_KNIGHT_OF_PENTACLES.png`                                     | `8a7d3db3d21b68cdd002cd3e35840053ffd338343089ddabbec0fe247cac3738` |
| 34     | `C13` | Король Пентаклей    | `C13THE_KING_OF_PENTACLES.png`                                       | `8ddde7aaef840f8496d9c4ebbcb08282af0313e60222d671cdb4db86fe0d724e` |
| 35     | `C14` | Королева Пентаклей  | `C14THE_QUEEN_OF_PENTACLES.png`                                      | `7f54badb7adbac1e2ad626f72376c18fe7c735433fff3a9b565e93be09050a70` |
| 36     | `K01` | Туз Кубков          | `K01_THE_ACE_OF_CUPS_CYBERLIFE_992x1586.png`                         | `4ac4018c387b6bd8a0eefcfc7725676a60ccac0c5d993049691b14777ed0b060` |
| 37     | `K02` | Двойка Кубков       | `K02_THE_TWO_OF_CUPS.png`                                            | `58b09100b6561365948bfa066880d205145fc755ea301a16d127fc59edf46e1d` |
| 38     | `K03` | Тройка Кубков       | `K03_THE_THREE_OF_CUPS.png`                                          | `cb6567dfd9a0ee4ea920081451c946f1e14bde7f7d3e673037a7b68bee4e8556` |
| 39     | `K04` | Четвёрка Кубков     | `K04_THE_FOUR_OF_CUPS.png`                                           | `0e2882c105df20fc462cfac4609ff9327de43340e3869035ff5224831d255dea` |
| 40     | `K05` | Пятёрка Кубков      | `K05_THE_FIVE_OF_CUPS.png`                                           | `13437e4e0e4d0f5ce81bca2328017b8d45fdf7dc250bb69b41714db4bb4506a3` |
| 41     | `K06` | Шестёрка Кубков     | `K06_THE_SIX_OF_CUPS.png`                                            | `57fb9c90ed3e9af783966a3676a46ce00053b4dfec0448a1efaa8581a7c746f2` |
| 42     | `K07` | Семёрка Кубков      | `K07_THE_SEVEN_OF_CUPS.png`                                          | `79d1bcb1c232ae90378d064c1acad19759a1e809825bf365731ea8ffafc048f0` |
| 43     | `K08` | Восьмёрка Кубков    | `K08_THE_EIGHT_OF_CUPS.png`                                          | `959094222a1d766b0d8e41b419bd03a1747b529e8582977eaee03fcca2b808d8` |
| 44     | `K09` | Девятка Кубков      | `K09_THE_NINE_OF_CUPS.png`                                           | `0fc1ac422c1548644970fc3735f4df39d59c64c2f24db08d94630b7339f3c90b` |
| 45     | `K10` | Десятка Кубков      | `K10_THE_TEN_OF_CUPS.png`                                            | `45aba2e00ff466b6883bf6de3da4a00513824f87caf500fad6cbff43d824ca63` |
| 46     | `K11` | Паж Кубков          | `K11THE_PAGE_OF_CUPS.png`                                            | `67dee074cd37af758067d85faf124db62e7b725eccd0808a5fe57d3d4328ef24` |
| 47     | `K12` | Рыцарь Кубков       | `K12THE_KNIGHT_OF_CUPS.png`                                          | `981f9900ec270d06991db59c909b083ab58d5f4ac2f63cf606ac5ceffe67bad7` |
| 48     | `K13` | Король Кубков       | `K13THE_KING_OF_CUPS.png`                                            | `c2a8b721402eb8952e71bedca55c5e7fd1f8776f17dc751e21a66276317800d0` |
| 49     | `K14` | Королева Кубков     | `K14THE_QUEEN_OF_CUPS.png`                                           | `75446c97380a455288ce1781c9c06d6b930011981051c0ad302319410e95a5dc` |
| 50     | `S01` | Туз Мечей           | `S01_THE_ACE_OF_SWORDS_992x1586.png`                                 | `44aac1018bf646597e8f1bbb2c29080b9774550502baed961517f24bc2d6a008` |
| 51     | `S02` | Двойка Мечей        | `S02_THE_TWO_OF_SWORDS_992x1586.png`                                 | `6df0f230f38cb3ca61035b48dfe4b256c58c9bd4512f0157c622c21f3467aae9` |
| 52     | `S03` | Тройка Мечей        | `S03_THE_THREE_OF_SWORDS_992x1586.png`                               | `80f2c482579aaa5a62a65e77d33bcc31db3c547a1163046dacf604e6556a6c57` |
| 53     | `S04` | Четвёрка Мечей      | `S04_THE_FOUR_OF_SWORDS_992x1586.png`                                | `d84015307117ac7bfed6828d94518f1e72329137dc91fc81f450cbfdd2a33744` |
| 54     | `S05` | Пятёрка Мечей       | `S05_THE_FIVE_OF_SWORDS_992x1586.png`                                | `d0d1b7d18cd8104bf339d6e4cf3fd1a5a8337ba2b64d9b9cdd503644b6ba7fe4` |
| 55     | `S06` | Шестёрка Мечей      | `S06_THE_SIX_OF_SWORDS_992x1586.png`                                 | `ebff35faca8275df053a518cdfed60bf9588004b4418eadc00189853ae5642e3` |
| 56     | `S07` | Семёрка Мечей       | `S07_THE_SEVEN_OF_SWORDS_992x1586.png`                               | `6a3e48ac56929c7fef0475a160af1667a4ac88ad9d7a74842047b4b2e7e94c0f` |
| 57     | `S08` | Восьмёрка Мечей     | `S08_THE_EIGHT_OF_SWORDS_992x1586.png`                               | `02c49eab8d58a212875ab6d63146713d4ee75e1e5f951fbe28232c61cb722467` |
| 58     | `S09` | Девятка Мечей       | `S09_THE_NINE_OF_SWORDS_992x1586.png`                                | `adf131161afe41de584cc2fcf24e385191c08508b407402ade39880050afa679` |
| 59     | `S10` | Десятка Мечей       | `S10_THE_TEN_OF_SWORDS_992x1586.png`                                 | `2c23035dc62a3ca67999531075834877a2fca1b78ad7429eb02d56c01e6475be` |
| 60     | `S11` | Паж Мечей           | `S11THE_PAGE_OF_SWORDS.png`                                          | `2a02cb3d4b20686ab52481032ae17aebef52c548b54523be554d6abcb258ba6d` |
| 61     | `S12` | Рыцарь Мечей        | `S12THE_KNIGHT_OF_SWORDS.png`                                        | `b40903051fd2d0a8300c2906743cb836a239881961a36bf57da6f9cba47ccb6a` |
| 62     | `S13` | Король Мечей        | `S13THE_KING_OF_SWORDS.png`                                          | `2ef76cee70dd368ea57aff1dcda9bf2a93ba160e0f9c56b5a555fdc3cea9e02e` |
| 63     | `S14` | Королева Мечей      | `S14THE_QUEEN_OF_SWORDS.png`                                         | `7a6cf801bfdc4d928ac512165c923ebcf03c902fac1da7efa4cdfc0c2c66e074` |
| 64     | `W01` | Туз Жезлов          | `W01THE_ACE_OF_WANDS.png`                                            | `d1199586051d42fb4c7df1d829b0f09fcea00734994f1e031fddcb174e23e0e2` |
| 65     | `W02` | Двойка Жезлов       | `W02THE_TWO_OF_WANDS_992x1586.png`                                   | `813976e9a6164c311c5ee1b13c3b573f162206b8892b613e7898f62958810ada` |
| 66     | `W03` | Тройка Жезлов       | `W03THE_THREE_OF_WANDS_992x1586.png`                                 | `21e643846e1f3be1085e155bdf8bdedc56c6d177e6febc5a51fe7e458d65afec` |
| 67     | `W04` | Четвёрка Жезлов     | `W04THE_FOUR_OF_WANDS_992x1586.png`                                  | `f93d6efd504b901e9676253c27164bf7eadad8dc7b55fc7a655b3c99385c29f6` |
| 68     | `W05` | Пятёрка Жезлов      | `W05THE_FIVE_OF_WANDS_992x1586.png`                                  | `837d46ed9b4beff3b7ea37fb32f4a69128545148bb85f4ad047ee04dfff9031b` |
| 69     | `W06` | Шестёрка Жезлов     | `W06THE_SIX_OF_WANDS_992x1586.png`                                   | `5285b57a7ae1c234947c05fded3e4c02f04a7249ecc1ca01aa48eb3e2121bfb5` |
| 70     | `W07` | Семёрка Жезлов      | `W07THE_SEVEN_OF_WANDS_992x1586.png`                                 | `0aa125352e668f35b4113722a881cfa9160b8a9994025e490952e394ba6a3316` |
| 71     | `W08` | Восьмёрка Жезлов    | `W08THE_EIGHT_OF_WANDS_992x1586.png`                                 | `931169493105842b6718c8c78d53fbaac1b3df8df493b7f6009292830e79a424` |
| 72     | `W09` | Девятка Жезлов      | `W09THE_NINE_OF_WANDS_992x1586.png`                                  | `4797b77c206fa5a5ad590528c0bd5f5a5b3751d3ee485d2242315dded578b38a` |
| 73     | `W10` | Десятка Жезлов      | `W10THE_TEN_OF_WANDS_992x1586.png`                                   | `6387043bfa6ce5ac5fe35f0a38f7a31d9a77c9128730aab689196968b9714342` |
| 74     | `W11` | Паж Жезлов          | `W11THE_PAGE_OF_WANDS.png`                                           | `a4f2e4a1a5e4d84493c3a7713e86d23fee1404c384b33f79f8d1b2fb962097e5` |
| 75     | `W12` | Рыцарь Жезлов       | `W12THE_KNIGHT_OF_WANDS.png`                                         | `34bc00f1b7748259a67aa9838f9c1a0ba0ad6d43a814b14da721fef6e3bb3244` |
| 76     | `W13` | Король Жезлов       | `W13THE_KING_OF_WANDS.png`                                           | `ba8ea7a990dea2aadb97ee6f0ecd7d7c871b593e26a79dfecf99de5954f12032` |
| 77     | `W14` | Королева Жезлов     | `W14THE_QUEEN_OF_WANDS.png`                                          | `ece48ce4d88c2d0ef77975fa27c0ef1a65d35c860bf817dd7ccec18479ebc6cc` |
