# Batch 3 retrieval-label review

These are assistant-reviewed judgments based on saved source revisions. Independent human review is pending. The original 40 labels and splits are unchanged; review can happen after implementation, as authorized. Corrections must produce a new dataset version, leaving this file and its measured report intact.

Grades: 3 direct match; 2 related identity; 1 broader relevance. Empty labels mean expected abstention for this bounded catalogue. Unjudged entities count as zero for diagnostic precision; labels are not exhaustive.

| ID | Split | Kind | Query / filters | Judgments | Rationale |
| --- | --- | --- | --- | --- | --- |
| q01 | tuning | place | British Museum | [Q6373](https://www.wikidata.org/wiki/Special:EntityData/Q6373.json?revision=2559531054)=3 | Named national collection. |
| q02 | held_out | place | V&A | [Q213322](https://www.wikidata.org/wiki/Special:EntityData/Q213322.json?revision=2555867228)=3, [Q131336099](https://www.wikidata.org/wiki/Special:EntityData/Q131336099.json?revision=2286394474)=2 | Public abbreviation and distinct building identity. |
| q03 | tuning | place | Tate Modern | [Q193375](https://www.wikidata.org/wiki/Special:EntityData/Q193375.json?revision=2548981594)=3 | Named gallery. |
| q04 | held_out | place | St Paul's Cathedral | [Q173882](https://www.wikidata.org/wiki/Special:EntityData/Q173882.json?revision=2532130365)=3 | Current cathedral, not its predecessor. |
| q05 | tuning | place | underground wartime government command rooms | [Q1024854](https://www.wikidata.org/wiki/Special:EntityData/Q1024854.json?revision=2549918298)=3 | WWII Cabinet War Rooms. |
| q06 | held_out | place | Egyptian and Sudanese archaeological objects | [Q2002512](https://www.wikidata.org/wiki/Special:EntityData/Q2002512.json?revision=2502043856)=3, [Q6373](https://www.wikidata.org/wiki/Special:EntityData/Q6373.json?revision=2559531054)=1 | Petrie collections; British Museum broader relevance. |
| q07 | tuning | place | Royal Navy cruiser on the Thames | [Q757178](https://www.wikidata.org/wiki/Special:EntityData/Q757178.json?revision=2540167324)=3 | HMS Belfast is the cruiser; Cutty Sark is a clipper. |
| q08 | held_out | place | medicinal plants grown by apothecaries; {"categories": ["park"]} | [Q1069148](https://www.wikidata.org/wiki/Special:EntityData/Q1069148.json?revision=2485195081)=3 | Physic garden foundation and purpose. |
| q09 | tuning | place | psychoanalysis and Sigmund Freud home | [Q1455777](https://www.wikidata.org/wiki/Special:EntityData/Q1455777.json?revision=2534557271)=3 | Former home with psychoanalytic couch. |
| q10 | held_out | place | Charles Darwin's house and evolution | [Q3038318](https://www.wikidata.org/wiki/Special:EntityData/Q3038318.json?revision=2552211028)=3 | Down House, not a generic natural-history museum. |
| q11 | tuning | place | astronomy navigation and the prime meridian | [Q192988](https://www.wikidata.org/wiki/Special:EntityData/Q192988.json?revision=2535320714)=3 | Royal Observatory historical role. |
| q12 | held_out | place | William Morris Arts and Crafts home | [Q3422736](https://www.wikidata.org/wiki/Special:EntityData/Q3422736.json?revision=2512858412)=3 | Red House design and resident. |
| q13 | tuning | place | architectural models collected by John Soane; {"categories": ["museum"]} | [Q2060860](https://www.wikidata.org/wiki/Special:EntityData/Q2060860.json?revision=2534555307)=3 | Soane house collection. |
| q14 | held_out | place | Tudor and Baroque royal palace | [Q205666](https://www.wikidata.org/wiki/Special:EntityData/Q205666.json?revision=2534565357)=3 | Two named architectural periods. |
| q15 | tuning | place | Gothic church rebuilt by Christopher Wren; {"categories": ["church"]} | [Q916327](https://www.wikidata.org/wiki/Special:EntityData/Q916327.json?revision=2285847049)=3 | Gothic Aldermary contrasts with Baroque cathedral. |
| q16 | held_out | place | natural history dinosaur specimens; {"categories": ["museum"]} | [Q309388](https://www.wikidata.org/wiki/Special:EntityData/Q309388.json?revision=2557670521)=3 | Natural History Museum life/earth science collection. |
| q17 | tuning | place | science and technology museum; {"categories": ["museum"]} | [Q674773](https://www.wikidata.org/wiki/Special:EntityData/Q674773.json?revision=2539827245)=3 | Science Museum collection scope. |
| q18 | held_out | place | history of London docks and river trade; {"categories": ["museum"]} | [Q2904846](https://www.wikidata.org/wiki/Special:EntityData/Q2904846.json?revision=2549846039)=3 | Docklands history, not the whole-city museum. |
| q19 | tuning | place | transgender non-binary community archive | [Q109498218](https://www.wikidata.org/wiki/Special:EntityData/Q109498218.json?revision=2379348613)=3 | Collection of lived experiences, not visiting readiness. |
| q20 | held_out | place | Western European paintings thirteenth nineteenth century; {"categories": ["museum"]} | [Q180788](https://www.wikidata.org/wiki/Special:EntityData/Q180788.json?revision=2553638476)=3 | National Gallery collection period. |
| q21 | tuning | place | portraits of famous British people | [Q238587](https://www.wikidata.org/wiki/Special:EntityData/Q238587.json?revision=2556207771)=3 | National Portrait Gallery collection. |
| q22 | held_out | place | British art from Tudor times; {"categories": ["museum"], "exclude_categories": ["church", "park"]} | [Q195436](https://www.wikidata.org/wiki/Special:EntityData/Q195436.json?revision=2539648312)=3 | Tate Britain historical collection. |
| q23 | tuning | place | modern art gallery in a former power station | [Q193375](https://www.wikidata.org/wiki/Special:EntityData/Q193375.json?revision=2548981594)=3 | Tate Modern reused Bankside station. |
| q24 | held_out | place | memorial to women in the Second World War; {"categories": ["monument"]} | [Q6906912](https://www.wikidata.org/wiki/Special:EntityData/Q6906912.json?revision=2527796364)=3 | Specific commemoration subject. |
| q25 | tuning | destination | Rome | [Q220](https://www.wikidata.org/wiki/Special:EntityData/Q220.json?revision=2559649321)=3 | Named destination. |
| q26 | held_out | destination | Paris | [Q90](https://www.wikidata.org/wiki/Special:EntityData/Q90.json?revision=2560099677)=3 | Named destination. |
| q27 | tuning | destination | Praha | [Q1085](https://www.wikidata.org/wiki/Special:EntityData/Q1085.json?revision=2553308770)=3 | Native-name alias. |
| q28 | held_out | destination | Leningrad | [Q656](https://www.wikidata.org/wiki/Special:EntityData/Q656.json?revision=2548934371)=3 | Historical city alias. |
| q29 | tuning | destination | Catalan capital on the Mediterranean | [Q1492](https://www.wikidata.org/wiki/Special:EntityData/Q1492.json?revision=2559705688)=3 | Barcelona cultural and geographic identity. |
| q30 | held_out | destination | Byzantine and Ottoman imperial capital | [Q406](https://www.wikidata.org/wiki/Special:EntityData/Q406.json?revision=2556807961)=3 | Istanbul historic imperial succession. |
| q31 | tuning | destination | Austrian capital on the Danube; {"country_codes": ["AT"]} | [Q1741](https://www.wikidata.org/wiki/Special:EntityData/Q1741.json?revision=2553605752)=3 | Vienna, not Budapest. |
| q32 | held_out | destination | Bohemian capital Romanesque Gothic Renaissance Baroque | [Q1085](https://www.wikidata.org/wiki/Special:EntityData/Q1085.json?revision=2553308770)=3 | Prague architecture and historical identity. |
| q33 | tuning | destination | Bavarian capital near the Alps | [Q1726](https://www.wikidata.org/wiki/Special:EntityData/Q1726.json?revision=2559522549)=3 | Munich, not Berlin. |
| q34 | held_out | destination | Polish capital on the Vistula; {"country_codes": ["PL"]} | [Q270](https://www.wikidata.org/wiki/Special:EntityData/Q270.json?revision=2548859567)=3 | Warsaw source identity and river. |
| q35 | tuning | destination | capital of Georgia on the Silk Road | [Q994](https://www.wikidata.org/wiki/Special:EntityData/Q994.json?revision=2556237580)=3 | Tbilisi historical crossroads. |
| q36 | held_out | destination | Lombardy Renaissance and fashion; {"country_codes": ["IT"]} | [Q490](https://www.wikidata.org/wiki/Special:EntityData/Q490.json?revision=2555087999)=3 | Milan regional and cultural role. |
| q37 | tuning | destination | German capital on the Spree | [Q64](https://www.wikidata.org/wiki/Special:EntityData/Q64.json?revision=2559997546)=3 | Berlin, not Hamburg/Munich. |
| q38 | held_out | destination | Hanseatic port on the Elbe | [Q1055](https://www.wikidata.org/wiki/Special:EntityData/Q1055.json?revision=2554347491)=3 | Hamburg maritime and political history. |
| q39 | tuning | destination | Roman settlement Londinium on the Thames; {"coverage": "discovery_only"} | [Q84](https://www.wikidata.org/wiki/Special:EntityData/Q84.json?revision=2559997710)=3 | London classical origin. |
| q40 | held_out | destination | Romanian capital nicknamed Paris of the East | [Q19660](https://www.wikidata.org/wiki/Special:EntityData/Q19660.json?revision=2560160061)=3 | Bucharest architectural nickname. |
| q41 | tuning | place | Tate | [Q193375](https://www.wikidata.org/wiki/Special:EntityData/Q193375.json?revision=2548981594)=3, [Q195436](https://www.wikidata.org/wiki/Special:EntityData/Q195436.json?revision=2539648312)=3 | Ambiguous shared institution name; either named branch is relevant. |
| q42 | held_out | place | Tate; {"categories": ["museum"]} | [Q193375](https://www.wikidata.org/wiki/Special:EntityData/Q193375.json?revision=2548981594)=3, [Q195436](https://www.wikidata.org/wiki/Special:EntityData/Q195436.json?revision=2539648312)=3 | Ambiguous institution with explicit category, preserving both branch identities. |
| q43 | tuning | place | National Gallery | [Q180788](https://www.wikidata.org/wiki/Special:EntityData/Q180788.json?revision=2553638476)=3 | Named gallery within the bounded London catalogue; other global galleries are outside current scope. |
| q44 | held_out | place | St Paul cathedral; {"categories": ["church"]} | [Q173882](https://www.wikidata.org/wiki/Special:EntityData/Q173882.json?revision=2532130365)=3 | Shortened saint name with explicit church filter; label refers to stored London cathedral evidence. |
| q45 | tuning | destination | Paris of the East | [Q19660](https://www.wikidata.org/wiki/Special:EntityData/Q19660.json?revision=2560160061)=3 | Potentially ambiguous nickname, judged only within this bounded destination catalogue. |
| q46 | held_out | destination | Byzantine Ottoman capital | [Q406](https://www.wikidata.org/wiki/Special:EntityData/Q406.json?revision=2556807961)=3 | Historical identities without a modern city name. |
| q47 | tuning | place | British Museum; {"country_codes": ["FR"]} | Expected empty result | No French places exist in the frozen London-only place corpus. |
| q48 | held_out | place | museum; {"categories": ["museum"], "exclude_categories": ["museum"]} | Expected empty result | Contradictory include/exclude must abstain. |
| q49 | tuning | destination | Rome; {"country_codes": ["AQ"]} | Expected empty result | No destination in the frozen catalogue has Antarctic country scope. |
| q50 | held_out | place | London; {"bounds": {"west": -1.0, "east": 1.0, "south": -1.0, "north": 1.0}} | Expected empty result | Equatorial bounds cannot match the London place corpus. |
| q51 | tuning | place | museum; {"radius": {"latitude": 0.0, "longitude": 0.0, "km": 1.0}} | Expected empty result | Equatorial one-km radius cannot match a London place. |
| q52 | held_out | destination | city; {"bounds": {"west": -1.0, "east": 1.0, "south": -1.0, "north": 1.0}} | Expected empty result | No equatorial destination exists in the frozen catalogue. |
| q53 | tuning | place | the and of | Expected empty result | No positive searchable terms; intentional abstention. |
| q54 | held_out | destination | -museum | Expected empty result | Negative-only query cannot broaden the scope. |
| q55 | tuning | place | zxqvplmnr 987654321 | Expected empty result | Nonsense identifiers have no supported entity or cultural meaning. |
| q56 | held_out | destination | zxqvplmnr 987654321 | Expected empty result | Nonsense identifiers have no supported destination meaning. |
