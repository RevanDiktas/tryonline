import { register } from '@shopify/web-pixels-extension';
import { tryonPixel } from './handler.js';

register(tryonPixel);
