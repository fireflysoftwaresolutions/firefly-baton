// Loads the brand tokens and the design system's stylesheet into every test page, so components render with their
// real colors, sizes and fonts, and axe checks contrast against them.
import tokens from '../src/brand/tokens.css' with {loader: 'text'};
import system from '../src/styles/system.css' with {loader: 'text'};
import {ICONS} from '../src/brand/icons';
import {registerIcons} from '../src/lib/icon/icon-table';

// The icons every screen draws, there before any test renders (the console loads them with its pages).
registerIcons(ICONS);

const style = document.createElement('style');
style.textContent = `${tokens}\n${system.replace(/@font-face\s*\{[^}]*\}/, '')}`;
document.head.append(style);
document.documentElement.lang = 'en';
