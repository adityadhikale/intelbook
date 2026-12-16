import localFont from "next/font/local";

// The IntelBook by CREST wordmark (BrandMark).
export const crestFont = localFont({
  src: "../fonts/Maharlika-Regular.ttf",
  weight: "400",
  style: "normal",
  display: "swap",
});
// IBM Plex Sans, the face of the whole app, from files in the repo (src/fonts/README.md): the
// build never calls Google Fonts. Each file is one variable font for weights 400 to 600 and
// covers one range of characters; the browser takes Latin Extended (₹, accented names) only
// for the characters that need it.
export const plexLatin = localFont({
  src: "../fonts/IBMPlexSans-Latin.woff2",
  weight: "400 600",
  style: "normal",
  display: "swap",
  variable: "--font-plex-latin",
  // The Latin Extended face carries the fallback, so the stack stays: Latin, Extended, fallback.
  adjustFontFallback: false,
  declarations: [
    {
      prop: "unicode-range",
      value:
        "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD",
    },
  ],
});

export const plexLatinExt = localFont({
  src: "../fonts/IBMPlexSans-LatinExt.woff2",
  weight: "400 600",
  style: "normal",
  display: "swap",
  variable: "--font-plex-ext",
  preload: false,
  declarations: [
    {
      prop: "unicode-range",
      value:
        "U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+0304, U+0308, U+0329, U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, U+2020, U+20A0-20AB, U+20AD-20C4, U+2113, U+2C60-2C7F, U+A720-A7FF",
    },
  ],
});
