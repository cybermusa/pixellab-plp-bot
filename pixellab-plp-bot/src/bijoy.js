// Pure-JS Bengali Unicode to ANSI (Bijoy / SutonnyMJ) converter
// Used only when the user enables "Bijoy: ON" for legacy Bengali fonts.

const POST_KAR_REORDER = [
  { uni: '\u09BF', ansi: 'w' }, // i-kar
  { uni: '\u09C7', ansi: '\u2020' }, // e-kar
  { uni: '\u09C8', ansi: '\u2030' } // oi-kar
];

const CONJUNCT_MAP = [
  ['\u0995\u09CD\u09B7\u09CD\u09AE', '\u00FF\u00F3'],
  ['\u0995\u09CD\u09B7', '\u00FF'],
  ['\u0995\u09CD\u09A4', '\u00B3'],
  ['\u0995\u09CD\u0995', '\u00B0'],
  ['\u0995\u09CD\u099F', '\u00B1'],
  ['\u0995\u09CD\u09B8', '\u00B7'],
  ['\u0997\u09CD\u09A7', '\u00BD'],
  ['\u0999\u09CD\u0995', '\u00C0'],
  ['\u0999\u09CD\u0997', '\u00C2'],
  ['\u099A\u09CD\u099A', '\u00C4'],
  ['\u099A\u09CD\u099B', '\u00C5'],
  ['\u099C\u09CD\u099E', '\u00C1'],
  ['\u099C\u09CD\u099C', '\u00C9'],
  ['\u099E\u09CD\u099A', '\u00CD'],
  ['\u099E\u09CD\u099C', '\u00CF'],
  ['\u099F\u09CD\u099F', '\u00D0'],
  ['\u09A3\u09CD\u09A1', '\u00D5'],
  ['\u09A4\u09CD\u09A4', '\u00D7'],
  ['\u09A4\u09CD\u09A5', '\u00D8'],
  ['\u09A4\u09CD\u09AE', '\u00DA'],
  ['\u09A6\u09CD\u09A6', '\u00DC'],
  ['\u09A6\u09CD\u09A7', '\u00DD'],
  ['\u09A8\u09CD\u09A4', '\u00E4'],
  ['\u09A8\u09CD\u09A6', '\u00E6'],
  ['\u09A8\u09CD\u09A7', '\u00E7'],
  ['\u09A8\u09CD\u09A8', '\u00E8'],
  ['\u09AA\u09CD\u09A4', '\u00EC'],
  ['\u09AA\u09CD\u09B0', 'c\u00D6'],
  ['\u09AC\u09CD\u09A6', '\u00F0'],
  ['\u09AC\u09CD\u09A7', '\u00F1'],
  ['\u09AE\u09CD\u09AA', '\u00F4'],
  ['\u09AE\u09CD\u09AC', '\u00F6'],
  ['\u09AE\u09CD\u09AD', '\u00F7'],
  ['\u09B6\u09CD\u099A', '\u00FC'],
  ['\u09B7\u09CD\u099F', '\u00F9'],
  ['\u09B7\u09CD\u09A0', '\u00FA'],
  ['\u09B8\u09CD\u0995', '\u00C8'],
  ['\u09B8\u09CD\u09A4', '\u00B8'],
  ['\u09B8\u09CD\u09A5', '\u00BA'],
  ['\u09B8\u09CD\u09AA', '\u00CA'],
  ['\u09B9\u09CD\u09AE', '\u00FE']
];

const CHAR_MAP = {
  '\u0985': 'A',
  '\u0986': 'Av',
  '\u0987': 'B',
  '\u0988': 'C',
  '\u0989': 'D',
  '\u098A': 'E',
  '\u098B': 'F',
  '\u098F': 'G',
  '\u0990': 'H',
  '\u0993': 'I',
  '\u0994': 'J',
  '\u0995': 'K',
  '\u0996': 'L',
  '\u0997': 'M',
  '\u0998': 'N',
  '\u0999': 'O',
  '\u099A': 'P',
  '\u099B': 'Q',
  '\u099C': 'R',
  '\u099D': 'S',
  '\u099E': 'T',
  '\u099F': 'U',
  '\u09A0': 'V',
  '\u09A1': 'W',
  '\u09A2': 'X',
  '\u09A3': 'Y',
  '\u09A4': 'Z',
  '\u09A5': '_',
  '\u09A6': '`',
  '\u09A7': 'a',
  '\u09A8': 'b',
  '\u09AA': 'c',
  '\u09AB': 'd',
  '\u09AC': 'e',
  '\u09AD': 'f',
  '\u09AE': 'g',
  '\u09AF': 'h',
  '\u09B0': 'i',
  '\u09B2': 'j',
  '\u09B6': 'k',
  '\u09B7': 'l',
  '\u09B8': 'm',
  '\u09B9': 'n',
  '\u09DC': 'o',
  '\u09DD': 'p',
  '\u09DF': 'q',
  '\u09CE': 'r',
  '\u0982': 's',
  '\u0983': 't',
  '\u0981': 'u',
  '\u09BE': 'v', // aa-kar
  '\u09C0': 'x', // ii-kar
  '\u09C1': 'y', // u-kar
  '\u09C2': '~', // uu-kar
  '\u09C3': '\u201E', // ri-kar
  '\u09CD': '&', // hasanta
  '\u0964': '|', // dari
  '\u09E6': '0',
  '\u09E7': '1',
  '\u09E8': '2',
  '\u09E9': '3',
  '\u09EA': '4',
  '\u09EB': '5',
  '\u09EC': '6',
  '\u09ED': '7',
  '\u09EE': '8',
  '\u09EF': '9'
};

export function unicodeToBijoy(input) {
  if (!input || !/[\u0980-\u09FF]/.test(input)) return input;

  let text = input;

  // Split o-kar and ou-kar into pre-kar + post-kar
  text = text.replace(/\u09CB/g, '\u09C7\u09BE'); // o-kar -> e-kar + aa-kar
  text = text.replace(/\u09CC/g, '\u09C7\u09D7'); // ou-kar -> e-kar + au-length

  // Reorder pre-base vowels (i-kar, e-kar, oi-kar) before consonant clusters
  for (const { uni } of POST_KAR_REORDER) {
    const regex = new RegExp(`([\u0995-\u09B9\u09DC-\u09DF](?:\u09CD[\u0995-\u09B9\u09DC-\u09DF])*)${uni}`, 'g');
    text = text.replace(regex, `${uni}$1`);
  }

  // Handle reph (r + hasanta + consonant -> consonant + reph)
  text = text.replace(/\u09B0\u09CD([\u0995-\u09B9\u09DC-\u09DF])/g, '$1\u00A9');

  // Handle ja-phala and ra-phala
  text = text.replace(/\u09CD\u09AF/g, '\u00A8');
  text = text.replace(/\u09CD\u09B0/g, '\u00D6');

  // Replace common conjuncts
  for (const [uni, ansi] of CONJUNCT_MAP) {
    text = text.split(uni).join(ansi);
  }

  // Replace pre-kar markers
  for (const { uni, ansi } of POST_KAR_REORDER) {
    text = text.split(uni).join(ansi);
  }
  text = text.replace(/\u09D7/g, '\u0161');

  // Map remaining individual characters
  let out = '';
  for (const ch of text) {
    out += CHAR_MAP[ch] ?? ch;
  }
  return out;
}
