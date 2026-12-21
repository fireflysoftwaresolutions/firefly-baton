// Loads the brand tokens and the base styles into every test page, so components render with their real colors,
// sizes and fonts, and axe checks contrast against them.
import tokens from '../src/brand/tokens.css' with {loader: 'text'};
import base from '../src/styles/base.css' with {loader: 'text'};

const style = document.createElement('style');
style.textContent = `${tokens}\n${base.replace(/@font-face\s*\{[^}]*\}/, '')}`;
document.head.append(style);
document.documentElement.lang = 'en';
