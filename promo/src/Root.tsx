import { Composition } from 'remotion';
import { Promo, TOTAL } from './Promo';
import { Film } from './film/Film';
import { TOTAL as FILM_TOTAL } from './film/timeline';

export const Root = () => (
  <>
    <Composition id="Film" component={Film} width={1920} height={1080} fps={30} durationInFrames={FILM_TOTAL} defaultProps={{ bgm: true }} />
    <Composition id="Promo" component={Promo} width={1920} height={1080} fps={30} durationInFrames={TOTAL} defaultProps={{ bgm: true }} />
  </>
);
