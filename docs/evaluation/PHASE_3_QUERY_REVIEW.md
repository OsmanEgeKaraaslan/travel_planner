# Phase 3 relevance labels for later review

Prepared from saved published evidence before measuring retrieval. The user authorized completing the phase with assistant-reviewed labels on 25 October 2026 and reviewing them afterward. **These are not human-validated labels.**

There are 40 fixed queries, split into 20 tuning and 20 held-out cases by alternating ID. Grades are 3 (direct), 2 (related identity), and 1 (broader relevance). Unjudged records count as zero, so judgments are incomplete and do not establish general travel recommendation quality. No source or production record was added for evaluation.

To request a correction, name the query ID and the expected place/city or grade. A changed label set must receive a new version and a new report; preserve this original benchmark. Every link below points to the saved source revision supporting the judgment. Coverage/visiting limitations continue to apply.

| ID / split | Query and filters | Relevant entity (grade) | Judgment rationale |
| --- | --- | --- | --- |
| q01 / tuning | British Museum | [British Museum / Q6373](https://www.wikidata.org/wiki/Special:EntityData/Q6373.json?revision=2559531054) (3) | Named national collection. |
| q02 / held_out | V&A | [Victoria and Albert Museum / Q213322](https://www.wikidata.org/wiki/Special:EntityData/Q213322.json?revision=2555867228) (3); [Victoria and Albert Museum / Q131336099](https://www.wikidata.org/wiki/Special:EntityData/Q131336099.json?revision=2286394474) (2) | Public abbreviation and distinct building identity. |
| q03 / tuning | Tate Modern | [Tate Modern / Q193375](https://www.wikidata.org/wiki/Special:EntityData/Q193375.json?revision=2548981594) (3) | Named gallery. |
| q04 / held_out | St Paul's Cathedral | [St Paul's Cathedral / Q173882](https://www.wikidata.org/wiki/Special:EntityData/Q173882.json?revision=2532130365) (3) | Current cathedral, not its predecessor. |
| q05 / tuning | underground wartime government command rooms | [Churchill War Rooms / Q1024854](https://www.wikidata.org/wiki/Special:EntityData/Q1024854.json?revision=2549918298) (3) | WWII Cabinet War Rooms. |
| q06 / held_out | Egyptian and Sudanese archaeological objects | [Petrie Museum of Egyptian Archaeology / Q2002512](https://www.wikidata.org/wiki/Special:EntityData/Q2002512.json?revision=2502043856) (3); [British Museum / Q6373](https://www.wikidata.org/wiki/Special:EntityData/Q6373.json?revision=2559531054) (1) | Petrie collections; British Museum broader relevance. |
| q07 / tuning | Royal Navy cruiser on the Thames | [HMS Belfast / Q757178](https://www.wikidata.org/wiki/Special:EntityData/Q757178.json?revision=2540167324) (3) | HMS Belfast is the cruiser; Cutty Sark is a clipper. |
| q08 / held_out | medicinal plants grown by apothecaries — `{"categories": ["park"]}` | [Chelsea Physic Garden / Q1069148](https://www.wikidata.org/wiki/Special:EntityData/Q1069148.json?revision=2485195081) (3) | Physic garden foundation and purpose. |
| q09 / tuning | psychoanalysis and Sigmund Freud home | [Freud Museum London / Q1455777](https://www.wikidata.org/wiki/Special:EntityData/Q1455777.json?revision=2534557271) (3) | Former home with psychoanalytic couch. |
| q10 / held_out | Charles Darwin's house and evolution | [Down House / Q3038318](https://www.wikidata.org/wiki/Special:EntityData/Q3038318.json?revision=2552211028) (3) | Down House, not a generic natural-history museum. |
| q11 / tuning | astronomy navigation and the prime meridian | [Royal Observatory / Q192988](https://www.wikidata.org/wiki/Special:EntityData/Q192988.json?revision=2535320714) (3) | Royal Observatory historical role. |
| q12 / held_out | William Morris Arts and Crafts home | [Red House / Q3422736](https://www.wikidata.org/wiki/Special:EntityData/Q3422736.json?revision=2512858412) (3) | Red House design and resident. |
| q13 / tuning | architectural models collected by John Soane — `{"categories": ["museum"]}` | [Sir John Soane's Museum / Q2060860](https://www.wikidata.org/wiki/Special:EntityData/Q2060860.json?revision=2534555307) (3) | Soane house collection. |
| q14 / held_out | Tudor and Baroque royal palace | [Hampton Court Palace / Q205666](https://www.wikidata.org/wiki/Special:EntityData/Q205666.json?revision=2534565357) (3) | Two named architectural periods. |
| q15 / tuning | Gothic church rebuilt by Christopher Wren — `{"categories": ["church"]}` | [St Mary Aldermary / Q916327](https://www.wikidata.org/wiki/Special:EntityData/Q916327.json?revision=2285847049) (3) | Gothic Aldermary contrasts with Baroque cathedral. |
| q16 / held_out | natural history dinosaur specimens — `{"categories": ["museum"]}` | [Natural History Museum / Q309388](https://www.wikidata.org/wiki/Special:EntityData/Q309388.json?revision=2557670521) (3) | Natural History Museum life/earth science collection. |
| q17 / tuning | science and technology museum — `{"categories": ["museum"]}` | [Science Museum / Q674773](https://www.wikidata.org/wiki/Special:EntityData/Q674773.json?revision=2539827245) (3) | Science Museum collection scope. |
| q18 / held_out | history of London docks and river trade — `{"categories": ["museum"]}` | [London Museum Docklands / Q2904846](https://www.wikidata.org/wiki/Special:EntityData/Q2904846.json?revision=2549846039) (3) | Docklands history, not the whole-city museum. |
| q19 / tuning | transgender non-binary community archive | [Museum of Transology / Q109498218](https://www.wikidata.org/wiki/Special:EntityData/Q109498218.json?revision=2379348613) (3) | Collection of lived experiences, not visiting readiness. |
| q20 / held_out | Western European paintings thirteenth nineteenth century — `{"categories": ["museum"]}` | [National Gallery / Q180788](https://www.wikidata.org/wiki/Special:EntityData/Q180788.json?revision=2553638476) (3) | National Gallery collection period. |
| q21 / tuning | portraits of famous British people | [National Portrait Gallery / Q238587](https://www.wikidata.org/wiki/Special:EntityData/Q238587.json?revision=2556207771) (3) | National Portrait Gallery collection. |
| q22 / held_out | British art from Tudor times — `{"categories": ["museum"], "exclude_categories": ["church", "park"]}` | [Tate Britain / Q195436](https://www.wikidata.org/wiki/Special:EntityData/Q195436.json?revision=2539648312) (3) | Tate Britain historical collection. |
| q23 / tuning | modern art gallery in a former power station | [Tate Modern / Q193375](https://www.wikidata.org/wiki/Special:EntityData/Q193375.json?revision=2548981594) (3) | Tate Modern reused Bankside station. |
| q24 / held_out | memorial to women in the Second World War — `{"categories": ["monument"]}` | [Monument to the Women of World War II / Q6906912](https://www.wikidata.org/wiki/Special:EntityData/Q6906912.json?revision=2527796364) (3) | Specific commemoration subject. |
| q25 / tuning | Rome | [Rome / Q220](https://www.wikidata.org/wiki/Special:EntityData/Q220.json?revision=2559649321) (3) | Named destination. |
| q26 / held_out | Paris | [Paris / Q90](https://www.wikidata.org/wiki/Special:EntityData/Q90.json?revision=2560099677) (3) | Named destination. |
| q27 / tuning | Praha | [Prague / Q1085](https://www.wikidata.org/wiki/Special:EntityData/Q1085.json?revision=2553308770) (3) | Native-name alias. |
| q28 / held_out | Leningrad | [Saint Petersburg / Q656](https://www.wikidata.org/wiki/Special:EntityData/Q656.json?revision=2548934371) (3) | Historical city alias. |
| q29 / tuning | Catalan capital on the Mediterranean | [Barcelona / Q1492](https://www.wikidata.org/wiki/Special:EntityData/Q1492.json?revision=2559705688) (3) | Barcelona cultural and geographic identity. |
| q30 / held_out | Byzantine and Ottoman imperial capital | [Istanbul / Q406](https://www.wikidata.org/wiki/Special:EntityData/Q406.json?revision=2556807961) (3) | Istanbul historic imperial succession. |
| q31 / tuning | Austrian capital on the Danube — `{"country_codes": ["AT"]}` | [Vienna / Q1741](https://www.wikidata.org/wiki/Special:EntityData/Q1741.json?revision=2553605752) (3) | Vienna, not Budapest. |
| q32 / held_out | Bohemian capital Romanesque Gothic Renaissance Baroque | [Prague / Q1085](https://www.wikidata.org/wiki/Special:EntityData/Q1085.json?revision=2553308770) (3) | Prague architecture and historical identity. |
| q33 / tuning | Bavarian capital near the Alps | [Munich / Q1726](https://www.wikidata.org/wiki/Special:EntityData/Q1726.json?revision=2559522549) (3) | Munich, not Berlin. |
| q34 / held_out | Polish capital on the Vistula — `{"country_codes": ["PL"]}` | [Warsaw / Q270](https://www.wikidata.org/wiki/Special:EntityData/Q270.json?revision=2548859567) (3) | Warsaw source identity and river. |
| q35 / tuning | capital of Georgia on the Silk Road | [Tbilisi / Q994](https://www.wikidata.org/wiki/Special:EntityData/Q994.json?revision=2556237580) (3) | Tbilisi historical crossroads. |
| q36 / held_out | Lombardy Renaissance and fashion — `{"country_codes": ["IT"]}` | [Milan / Q490](https://www.wikidata.org/wiki/Special:EntityData/Q490.json?revision=2555087999) (3) | Milan regional and cultural role. |
| q37 / tuning | German capital on the Spree | [Berlin / Q64](https://www.wikidata.org/wiki/Special:EntityData/Q64.json?revision=2559997546) (3) | Berlin, not Hamburg/Munich. |
| q38 / held_out | Hanseatic port on the Elbe | [Hamburg / Q1055](https://www.wikidata.org/wiki/Special:EntityData/Q1055.json?revision=2554347491) (3) | Hamburg maritime and political history. |
| q39 / tuning | Roman settlement Londinium on the Thames — `{"coverage": "discovery_only"}` | [London / Q84](https://www.wikidata.org/wiki/Special:EntityData/Q84.json?revision=2559997710) (3) | London classical origin. |
| q40 / held_out | Romanian capital nicknamed Paris of the East | [Bucharest / Q19660](https://www.wikidata.org/wiki/Special:EntityData/Q19660.json?revision=2560160061) (3) | Bucharest architectural nickname. |

The label artifact retains original source attribution and licence metadata. Wikidata facts are CC0. Wikipedia-derived evidence remains attributed to Wikipedia contributors under CC BY-SA 4.0. These labels are evaluation annotations, not additional facts inserted into the catalogue.
