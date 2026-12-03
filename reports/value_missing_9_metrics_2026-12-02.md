# Stocks missing one or more of the nine Value ranking metrics

- Preview snapshot: 2026-12-02
- Stocks in preview: 2358
- Missing at least one metric: 456
- All nine metrics present: 1902
- Provisional preview status: 1913 rankable; 445 incomplete.
- Earnings growth calculated from two annual Upstox PAT periods: 619 inventory rows.
- Growth formula: (latest annual PAT − prior annual PAT) ÷ absolute prior annual PAT × 100; zero or unavailable prior PAT is left missing.

## Upstox availability check

Checked each gap against the latest archived Upstox row (snapshot 2026-12-02). None of the missing metrics below had a non-null direct Upstox metric value. The final column counts stocks with no Upstox snapshot at all; these need a fresh API request before Upstox availability can be confirmed.

| Metric | Preview gaps | Direct Upstox value found | No Upstox snapshot |
|---|---:|---:|---:|
| P/E | 10 | 0 | 8 |
| P/B | 9 | 0 | 8 |
| EV/EBITDA | 10 | 0 | 8 |
| FCF yield | 445 | 0 | 8 |
| OCF/EV yield | 450 | 0 | 8 |
| ROE | 7 | 0 | 4 |
| ROCE | 7 | 0 | 4 |
| Debt/equity | 269 | 0 | 4 |
| Earnings growth | 63 | 0 | 6 |

The eight symbols without any Upstox snapshot are LAL, NAGAFERT, RAJVIR, REPL, STYLEBAAZA, UMIYA-MRO, VIKASLIFE, and ZEELEARN. A targeted refresh was attempted, but DNS resolution for the NSE equity master failed before the Upstox requests began; those symbols remain unverified by a new API call. The other archived rows contain no direct ratio value for their respective gaps.

For the gaps that do have an Upstox snapshot, the statement inputs also explain why the direct ratios could not be formed:

| Metric | Upstox rows with snapshot | Relevant inputs present in those rows |
|---|---:|---|
| P/E | 2 | 0 have Upstox PAT or market cap |
| P/B | 1 | 0 have Upstox equity or market cap |
| EV/EBITDA | 2 | 0 have Upstox PAT, equity, debt, or market cap |
| FCF yield | 437 | 346 have OCF; 0 have CapEx or market cap |
| OCF/EV yield | 442 | 350 have OCF and 347 have cash; 0 have market cap or debt |
| ROE | 3 | 0 have Upstox PAT or equity |
| ROCE | 3 | 0 have extracted earnings, equity, or debt inputs |
| Debt/equity | 265 | 218 have equity; 0 have total debt |
| Earnings growth | 57 | 11 have latest PAT and 1 has prior PAT; none has a complete annual pair |

## Missing count by metric

| Metric | Available | Missing |
|---|---:|---:|
| P/E | 2348 | 10 |
| P/B | 2349 | 9 |
| EV/EBITDA | 2348 | 10 |
| FCF yield | 1913 | 445 |
| OCF/EV yield | 1908 | 450 |
| ROE | 2351 | 7 |
| ROCE | 2351 | 7 |
| Debt/equity | 2089 | 269 |
| Earnings growth | 2295 | 63 |

## Stock-by-stock missing fields

| Stock | Missing metrics | Preview status |
|---|---|---|
| 3BBLACKBIO | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| AASTHA | Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| ABAN | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ABB | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ABBOTINDIA | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| ABMKNO | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ACCELYA | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ACEVECTOR | FCF yield, OCF/EV yield | INCOMPLETE |
| ACGL | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| ACSTECH | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ADDIND | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ADROITIND | FCF yield, OCF/EV yield | INCOMPLETE |
| ADVAIT | FCF yield, OCF/EV yield | INCOMPLETE |
| AEPL | FCF yield, OCF/EV yield | INCOMPLETE |
| AEQUS | FCF yield, OCF/EV yield | INCOMPLETE |
| AEROPLANE | FCF yield, OCF/EV yield | INCOMPLETE |
| AGL | FCF yield, OCF/EV yield | INCOMPLETE |
| AGOL | FCF yield, OCF/EV yield | INCOMPLETE |
| AGSTRA | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| AKSHOPTFBR | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ALFREDHE | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ALPINETEX | FCF yield, OCF/EV yield | INCOMPLETE |
| ALUFLUOR | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| AMAGI | FCF yield, OCF/EV yield | INCOMPLETE |
| AMAL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| AMARJOTHI | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| AMBALALSA | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ANDREWYU | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ANKITMETAL | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| ANNU | FCF yield, OCF/EV yield | INCOMPLETE |
| ANSALAPI | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ANSALBU | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ANTGRAPHIC | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| AONESTEELS | FCF yield, OCF/EV yield | INCOMPLETE |
| ARCL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ARDEE | FCF yield, OCF/EV yield | INCOMPLETE |
| ARHAM | Debt/equity, OCF/EV yield | PROVISIONAL_REVIEW |
| ARIHANT | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ARMEE | FCF yield, OCF/EV yield | INCOMPLETE |
| ARSHIYA | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ASIANTNE | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ASMS | FCF yield, OCF/EV yield | INCOMPLETE |
| ASTAR | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ASTRON | FCF yield, OCF/EV yield | INCOMPLETE |
| AUGMONT | FCF yield, OCF/EV yield | INCOMPLETE |
| AUSTENG | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| AVANCE | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| AXTEL | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| AZADIND | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BAHETI | Debt/equity, OCF/EV yield | PROVISIONAL_REVIEW |
| BAJAJST | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BATLIBOI | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BAYERCROP | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| BCPL | FCF yield, OCF/EV yield | INCOMPLETE |
| BCSSL | FCF yield, OCF/EV yield | INCOMPLETE |
| BEEKAY | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BELDING | Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| BELLACASA | FCF yield, OCF/EV yield | INCOMPLETE |
| BENARAS | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| BENGALASM | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BHARATCOAL | FCF yield, OCF/EV yield | INCOMPLETE |
| BI | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BIMETAL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BIRLAPREC | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BLACKROSE | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BLEL | FCF yield, OCF/EV yield | INCOMPLETE |
| BLIL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BLSPOLY | FCF yield, OCF/EV yield | INCOMPLETE |
| BLUECLOUDS | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BNAGROCHEM | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BNALTD | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BONDADA | FCF yield, OCF/EV yield | INCOMPLETE |
| BONFIG | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BONLON | FCF yield, OCF/EV yield | INCOMPLETE |
| BPLPHARMA | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BRAHMINFRA | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BRAHMVIRAT | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| BRIGHTBR | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BRNL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BTTL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| BUILDPRO | FCF yield, OCF/EV yield | INCOMPLETE |
| CAPILLARY | FCF yield, OCF/EV yield | INCOMPLETE |
| CASTROLIND | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| CEINSYS | FCF yield, OCF/EV yield | INCOMPLETE |
| CFEL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| CGVAK | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| CHEMCRUX | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| CIEINDIA | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| CLEANMAX | FCF yield, OCF/EV yield | INCOMPLETE |
| CMICABLES | FCF yield, OCF/EV yield | INCOMPLETE |
| CMLL | FCF yield, OCF/EV yield | INCOMPLETE |
| CMPDI | FCF yield, OCF/EV yield | INCOMPLETE |
| CMRGREEN | FCF yield, OCF/EV yield | INCOMPLETE |
| COCKERILL | Debt/equity, Earnings growth, FCF yield, OCF/EV yield, ROCE, ROE | INCOMPLETE |
| COMFINTE | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| COMPEAU | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| CORDELIA | FCF yield, OCF/EV yield | INCOMPLETE |
| CPL | FCF yield, OCF/EV yield | INCOMPLETE |
| CRAVATEX | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| CRSL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| CRYSTALCP | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| CSM | FCF yield, OCF/EV yield | INCOMPLETE |
| DAICHI | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| DCMSIL | FCF yield, OCF/EV yield | INCOMPLETE |
| DECNGOLD | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| DEEP | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| DEEPA | FCF yield, OCF/EV yield | INCOMPLETE |
| DHABRIYA | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| DHARAN | FCF yield, OCF/EV yield | INCOMPLETE |
| DHATRE | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| DHOOTTRANS | FCF yield, OCF/EV yield | INCOMPLETE |
| DICIND | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| DSFCL | FCF yield, OCF/EV yield | INCOMPLETE |
| EASTWEST | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| EBIX | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ECORECO | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| EDUCOMP | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| EKI | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ELANTAS | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| ELEVATE | FCF yield, OCF/EV yield | INCOMPLETE |
| ELITECON | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| EMPIND | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| EMPOWER | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ENKEIWHEL | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| ENNATURE | Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| ENRIN | FCF yield, OCF/EV yield | INCOMPLETE |
| ESDS | FCF yield, OCF/EV yield | INCOMPLETE |
| EVONILE | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| FEL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| FELDVR | Debt/equity, Earnings growth, EV/EBITDA, FCF yield, OCF/EV yield, P/B, P/E, ROCE, ROE | INCOMPLETE |
| FERMENTA | FCF yield, OCF/EV yield | INCOMPLETE |
| FLEXITUFF | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| FLFL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| FOSECOIND | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| FRACTAL | FCF yield, OCF/EV yield | INCOMPLETE |
| FREDUN | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| FRONTSP | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| FUSIONCX | FCF yield, OCF/EV yield | INCOMPLETE |
| GANDHITUBE | FCF yield, OCF/EV yield | INCOMPLETE |
| GANGAFORGE | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| GAUDIUMIVF | FCF yield, OCF/EV yield | INCOMPLETE |
| GENCON | FCF yield, OCF/EV yield | INCOMPLETE |
| GENSOL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| GERMAN | FCF yield, OCF/EV yield | INCOMPLETE |
| GKB | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| GLASSWALL | FCF yield, OCF/EV yield | INCOMPLETE |
| GNRL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| GOLDENTOBC | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| GOODYEAR | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| GPTHEALTH | FCF yield, OCF/EV yield | INCOMPLETE |
| GRADIENTE | FCF yield, OCF/EV yield | INCOMPLETE |
| GRAUWEIL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| GRAVISSHO | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| GSPCROP | FCF yield, OCF/EV yield | INCOMPLETE |
| GSPLTRANS | FCF yield, OCF/EV yield | INCOMPLETE |
| GYFTR | FCF yield, OCF/EV yield | INCOMPLETE |
| HALDER | FCF yield, OCF/EV yield | INCOMPLETE |
| HALDYNGL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| HAWKINCOOK | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| HAZOOR | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| HBESD | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| HDFIRE | Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| HDIL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| HEADSUP | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| HEGRAPHITE | FCF yield, OCF/EV yield | INCOMPLETE |
| HEROMOTORS | FCF yield, OCF/EV yield | INCOMPLETE |
| HEXAGON | FCF yield, OCF/EV yield | INCOMPLETE |
| HEXT | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| HINDADH | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| HINDALUMI | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| HORIZONIND | FCF yield, OCF/EV yield | INCOMPLETE |
| HRYNSHP | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| HTEL | FCF yield, OCF/EV yield | INCOMPLETE |
| HUHTAMAKI | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| IGIL | FCF yield, OCF/EV yield | INCOMPLETE |
| IGLSPIRITS | Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| IL&FSTRANS | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| IMPEXFERRO | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| INA | FCF yield, OCF/EV yield | INCOMPLETE |
| INDOKEM | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| INDOMIM | FCF yield, OCF/EV yield | INCOMPLETE |
| INDTONER | FCF yield, OCF/EV yield | INCOMPLETE |
| INNOVISION | FCF yield, OCF/EV yield | INCOMPLETE |
| INVPRECQ | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| IPRINGLTD | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ISTLTD | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ITL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| IWP | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| JAYKAY | FCF yield, OCF/EV yield | INCOMPLETE |
| JENBURPH | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| JISLDVREQS | Earnings growth, EV/EBITDA, FCF yield, OCF/EV yield, P/E, ROCE, ROE | INCOMPLETE |
| JKSHAH | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| JNPR | FCF yield, OCF/EV yield | INCOMPLETE |
| JPL | FCF yield, OCF/EV yield | INCOMPLETE |
| JSIPL | FCF yield, OCF/EV yield | INCOMPLETE |
| JYOTIRES | FCF yield, OCF/EV yield | INCOMPLETE |
| KAMAHOLD | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| KAMANWALA | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| KANCHI | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| KANCOTEA | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| KANOHAR | FCF yield, OCF/EV yield | INCOMPLETE |
| KARAMTARA | FCF yield, OCF/EV yield | INCOMPLETE |
| KDGREEN | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| KENNAMET | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| KHAZANCHI | FCF yield, OCF/EV yield | INCOMPLETE |
| KIRLFER | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| KLBRENG-B | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| KMCSHIL | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| KNACK | FCF yield, OCF/EV yield | INCOMPLETE |
| KOTIC | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| KOVAI | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| KPL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| KSB | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| KSE | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| KUSUMGAR | FCF yield, OCF/EV yield | INCOMPLETE |
| KWIL | FCF yield, OCF/EV yield | INCOMPLETE |
| LAHOTIOV | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| LAKPRE | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| LAKSHMIMIL | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| LAL | Debt/equity, Earnings growth, EV/EBITDA, FCF yield, OCF/EV yield, P/B, P/E, ROCE, ROE | INCOMPLETE |
| LALITHAA | FCF yield, OCF/EV yield | INCOMPLETE |
| LANCER | FCF yield, OCF/EV yield | INCOMPLETE |
| LASA | Earnings growth | PROVISIONAL_REVIEW |
| LASERPOWER | FCF yield, OCF/EV yield | INCOMPLETE |
| LCCPROJECT | FCF yield, OCF/EV yield | INCOMPLETE |
| LCL | FCF yield, OCF/EV yield | INCOMPLETE |
| LEAPIND | FCF yield, OCF/EV yield | INCOMPLETE |
| LEENEE | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| LOTUSCHO | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| LUMINO | FCF yield, OCF/EV yield | INCOMPLETE |
| MADHAVIPL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MAFATIND | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MAHACOAL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MAJESAUT | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MAKERSL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MAMATA | Debt/equity, OCF/EV yield | PROVISIONAL_REVIEW |
| MANIKA | FCF yield, OCF/EV yield | INCOMPLETE |
| MANIPALHOS | FCF yield, OCF/EV yield | INCOMPLETE |
| MARSONS | FCF yield, OCF/EV yield | INCOMPLETE |
| MCCHRLS-B | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MEDICAPQ | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MEESHO | FCF yield, OCF/EV yield | INCOMPLETE |
| MENNPIS | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MEP | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MERCANTILE | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MERCURYEV | FCF yield, OCF/EV yield | INCOMPLETE |
| METROGLOBL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MIIL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MILKYMIST | FCF yield, OCF/EV yield | INCOMPLETE |
| MINALIND | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MITSU | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| MKEXIM | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MKJEWELS | FCF yield, OCF/EV yield | INCOMPLETE |
| MLKFOOD | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MMWL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MODINATUR | FCF yield, OCF/EV yield | INCOMPLETE |
| MODIS | FCF yield, OCF/EV yield | INCOMPLETE |
| MOHITE | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MOLBIO | FCF yield, OCF/EV yield | INCOMPLETE |
| MOMSBELIEF | Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| MONEYVIEW | FCF yield, OCF/EV yield | INCOMPLETE |
| MORARJEE | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MPDL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MPIMANIPAL | FCF yield, OCF/EV yield | INCOMPLETE |
| MSL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| MTEDUCARE | FCF yield, OCF/EV yield | INCOMPLETE |
| MVELECTRO | FCF yield, OCF/EV yield | INCOMPLETE |
| MYSORPETRO | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| NAGAFERT | Debt/equity, Earnings growth, EV/EBITDA, FCF yield, OCF/EV yield, P/B, P/E, ROCE, ROE | INCOMPLETE |
| NATIONSTD | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| NEAGI | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| NEPHROPLUS | FCF yield, OCF/EV yield | INCOMPLETE |
| NICCOPAR | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| NILE | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| NIMBSPROJ | FCF yield, OCF/EV yield | INCOMPLETE |
| NIRLON | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| NITTAGELA | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| NITYAS | FCF yield, OCF/EV yield | INCOMPLETE |
| NTCIND | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| OLIL | Debt/equity, OCF/EV yield | PROVISIONAL_REVIEW |
| OMNI | FCF yield, OCF/EV yield | INCOMPLETE |
| OMPOWER | FCF yield, OCF/EV yield | INCOMPLETE |
| ONEGLOBAL | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| ONIXSOLAR | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| OPTIFIN | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ORIENTCABL | Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| ORIRAIL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ORISSAMINE | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ORTEL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| OSIAHYPER | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| PACIFICI | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| PANCHMAHQ | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| PANORAMA | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| PARASHLTH | FCF yield, OCF/EV yield | INCOMPLETE |
| PARKHOSPS | FCF yield, OCF/EV yield | INCOMPLETE |
| PARNAXLAB | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| PARSVNATH | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| PAUSHAKLTD | FCF yield, OCF/EV yield | INCOMPLETE |
| PBMPOLY | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| PERMAGN | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| PERNIASPOP | FCF yield, OCF/EV yield | INCOMPLETE |
| PHOENXINTL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| PNGSREVA | FCF yield, OCF/EV yield | INCOMPLETE |
| POEL | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| POLYSPIN | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| POWERICA | FCF yield, OCF/EV yield | INCOMPLETE |
| PRADPME | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| PRANAV | FCF yield, OCF/EV yield | INCOMPLETE |
| PRASOLCHEM | FCF yield, OCF/EV yield | INCOMPLETE |
| PRAVEG | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| PREMCO | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| PRIORITY | Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| QUINT | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| RAIN | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| RAJESHEXPO | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| RAJPALAYAM | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| RAJVIR | Debt/equity, Earnings growth, EV/EBITDA, FCF yield, OCF/EV yield, P/B, P/E, ROCE, ROE | INCOMPLETE |
| RAMBHAJO | FCF yield, OCF/EV yield | INCOMPLETE |
| RENTOMOJO | FCF yield, OCF/EV yield | INCOMPLETE |
| REPL | EV/EBITDA, FCF yield, OCF/EV yield, P/B, P/E | INCOMPLETE |
| RETAIL | Earnings growth | PROVISIONAL_REVIEW |
| RHETAN | FCF yield, OCF/EV yield | INCOMPLETE |
| RIR | FCF yield, OCF/EV yield | INCOMPLETE |
| RKEC | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| RMC | FCF yield, OCF/EV yield | INCOMPLETE |
| RRECL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| RRIL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| RSL | FCF yield, OCF/EV yield | INCOMPLETE |
| RSYSTEMS | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| RTSPOWR | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| RUDRA | FCF yield, OCF/EV yield | INCOMPLETE |
| RUNWALENTR | FCF yield, OCF/EV yield | INCOMPLETE |
| SAATVIKGL | FCF yield, OCF/EV yield | INCOMPLETE |
| SAB | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SAIPARENT | FCF yield, OCF/EV yield | INCOMPLETE |
| SAMBANDAM | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SANOFI | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SANOFICONR | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SAPPL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SAYAJIIND | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SCANSTL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SCHAEFFLER | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SEDEMAC | FCF yield, OCF/EV yield | INCOMPLETE |
| SEIL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SEKURITIND | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| SELMC | Earnings growth | PROVISIONAL_REVIEW |
| SETUINFRA | FCF yield, OCF/EV yield | INCOMPLETE |
| SFCTECH | FCF yield, OCF/EV yield | INCOMPLETE |
| SGLRES | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SGRL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SHADOWFAX | FCF yield, OCF/EV yield | INCOMPLETE |
| SHANKESH | FCF yield, OCF/EV yield | INCOMPLETE |
| SHBAJRG | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SHERVANI | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SHILCTECH | FCF yield, OCF/EV yield | INCOMPLETE |
| SHILGRAVQ | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SHINDL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SHIPROCKET | FCF yield, OCF/EV yield | INCOMPLETE |
| SHIVAAGRO | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SHIVACEM | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| SHRADDHA | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SHRIKRISH | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SHRJAGP | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SHUKRAMED | FCF yield, OCF/EV yield | INCOMPLETE |
| SICAGEN | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SIEL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SIEMENS | FCF yield, OCF/EV yield | INCOMPLETE |
| SIKA | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SIMPLXREA | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SITINET | FCF yield, OCF/EV yield | INCOMPLETE |
| SKFINDUS | FCF yield, OCF/EV yield | INCOMPLETE |
| SKYWAYS | FCF yield, OCF/EV yield | INCOMPLETE |
| SMT | FCF yield, OCF/EV yield | INCOMPLETE |
| SONA | FCF yield, OCF/EV yield | INCOMPLETE |
| SPECTSTM | Debt/equity, OCF/EV yield | PROVISIONAL_REVIEW |
| SPELS | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SPLPETRO | Earnings growth | PROVISIONAL_REVIEW |
| SRIKPRIND | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SRIT | FCF yield, OCF/EV yield | INCOMPLETE |
| SRTL | FCF yield, OCF/EV yield | INCOMPLETE |
| SSRETAIL | Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| STLSTRINF | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| STYLEBAAZA | EV/EBITDA, FCF yield, OCF/EV yield, P/B, P/E | INCOMPLETE |
| SUDARSHAN | FCF yield, OCF/EV yield | INCOMPLETE |
| SUDEEPPHRM | FCF yield, OCF/EV yield | INCOMPLETE |
| SUNLOC | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SUNRAKSHAK | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SUNSHIEL | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| SUNSHINE | FCF yield, OCF/EV yield | INCOMPLETE |
| SUPTANERY | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SURYALA | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SVGLOBAL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SVLL | Earnings growth | PROVISIONAL_REVIEW |
| SWARNSAR | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SWASTIKAIN | FCF yield, OCF/EV yield | INCOMPLETE |
| SWISSMLTRY | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| SYMBIOTEC | FCF yield, OCF/EV yield | INCOMPLETE |
| TAALTECH | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| TAMBOLIIN | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| TARIL | FCF yield, OCF/EV yield | INCOMPLETE |
| TECHNOCRAF | FCF yield, OCF/EV yield | INCOMPLETE |
| TECHNVISN | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| TEMPSENS | FCF yield, OCF/EV yield | INCOMPLETE |
| TERAI | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| TGVSL | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| THAKDEV | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| TIMEX | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| TNTELE | FCF yield, OCF/EV yield | INCOMPLETE |
| TONBO | FCF yield, OCF/EV yield | INCOMPLETE |
| TOYAMSL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| TRANSPEK | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| TRITONV | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| TRIVENIPT | FCF yield, OCF/EV yield | INCOMPLETE |
| TUTIALKA | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| TVVISION | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| UDAYJEW | FCF yield, OCF/EV yield | INCOMPLETE |
| ULTRAMAR | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| UMESLTD | FCF yield, OCF/EV yield | INCOMPLETE |
| UMIYA-MRO | Debt/equity, Earnings growth, EV/EBITDA, FCF yield, OCF/EV yield, P/B, P/E, ROCE, ROE | INCOMPLETE |
| UNITEDPOLY | FCF yield, OCF/EV yield | INCOMPLETE |
| UPHOT | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| VADILENT | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| VAML | Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| VARMORA | FCF yield, OCF/EV yield | INCOMPLETE |
| VASUPRADA | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| VBL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| VEDAVAAG | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| VEDPOWER | Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| VEEFIN | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| VEEGALAND | FCF yield, OCF/EV yield | INCOMPLETE |
| VELJAN | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| VESUVIUS | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| VIDYAWIRES | FCF yield, OCF/EV yield | INCOMPLETE |
| VIJSOLX | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| VIKASLIFE | EV/EBITDA, FCF yield, OCF/EV yield, P/B, P/E | INCOMPLETE |
| VIRTUALG | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| VISHAL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| VISL | Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| VIVIMEDLAB | FCF yield, OCF/EV yield | INCOMPLETE |
| VIVOBIOT | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| VNL | FCF yield, OCF/EV yield | INCOMPLETE |
| VOEPL | FCF yield, OCF/EV yield | INCOMPLETE |
| VOGL | Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| VOITHPAPR | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| VTMLTD | FCF yield, OCF/EV yield | INCOMPLETE |
| WAKEFIT | FCF yield, OCF/EV yield | INCOMPLETE |
| WATERBASE | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| WEL | Earnings growth | PROVISIONAL_REVIEW |
| WELSPLSOL | Debt/equity, Earnings growth, FCF yield, OCF/EV yield | INCOMPLETE |
| WHBRADY | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| WPIL | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| XTRANET | FCF yield, OCF/EV yield | INCOMPLETE |
| YOGI | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
| ZEELEARN | EV/EBITDA, FCF yield, OCF/EV yield, P/B, P/E | INCOMPLETE |
| ZETWERK | FCF yield, OCF/EV yield | INCOMPLETE |
| ZFSTEERING | Debt/equity, FCF yield, OCF/EV yield | INCOMPLETE |
