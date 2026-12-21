// Loads the brand tokens and the design system's stylesheet into every test page, so components render with their
// real colors, sizes and fonts, and axe checks contrast against them.
import tokens from '../src/brand/tokens.css' with {loader: 'text'};
import system from '../src/styles/system.css' with {loader: 'text'};
import legacy from '../src/styles/legacy.css' with {loader: 'text'};

const style = document.createElement('style');
style.textContent = `${tokens}\n${system.replace(/@font-face\s*\{[^}]*\}/, '')}\n${legacy}`;
document.head.append(style);
document.documentElement.lang = 'en';
