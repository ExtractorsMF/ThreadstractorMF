"""Browser JavaScript evaluated in Threads profiles to read rendered media."""

# Kept inline as a Python string so it is included in ordinary wheel builds.
# The query's URL host check and video-to-post ownership rules are part of the
# browser fallback contract, independent of GraphQL or its response parser.
RENDERED_POSTS_JS = r"""() => {
    // Limitar el HTML parseado al contenedor principal reduce el
    // coste de la serializacion en perfiles largos; si no existe
    // (versiones antiguas de la pagina), se cae a document.body.
    const root = document.querySelector('main, [role="main"]') || document.body;
    const html = root.innerHTML;
    // valid codes: only those appearing in real /post/ links
    // (filters false positives like "code":"en_US")
    const validCodes = new Set();
    document.querySelectorAll('a[href*="/post/"]').forEach(a=>{
        const m=a.href.match(/\/post\/([^\/?#]+)/);
        if(m) validCodes.add(m[1]);
    });
    // positions of every valid code occurrence in full html
    const codePositions=[];
    for(const m of html.matchAll(/"code":"([^"]+)"/g)){
        if(validCodes.has(m[1])) codePositions.push({code:m[1], idx:m.index});
    }
    codePositions.sort((a,b)=>a.idx-b.idx);
    // GLOBAL video map: every non-empty video_versions array is
    // assigned to the nearest valid code AFTER it in the html.
    // (empirically each post's media JSON follows its code; a fixed
    // window around the first occurrence misses carousels/videos)
    const codeVideos={};
    const seenBase=new Set();
    for(const m of html.matchAll(/"video_versions":\[([^\]]*)\]/g)){
        if(!m[1].trim()) continue;
        const um=m[1].match(/"url":"([^"]+)"/);
        if(!um) continue;
        const u=um[1].replaceAll(/\\u0026/g,"&")
            .replaceAll(/\\u0025/g,"%").replace(/\\\//g,"/");
        if(!u.includes('.mp4')) continue;
        const base=u.split('?')[0];
        if(seenBase.has(base)) continue;
        seenBase.add(base);
        let owner=null;
        for(const cp of codePositions){
            if(cp.idx>=m.index && cp.idx-m.index<=80000){ owner=cp.code; break; }
        }
        if(!owner && codePositions.length){
            owner=codePositions[codePositions.length-1].code;
        }
        if(owner){
            (codeVideos[owner]=codeVideos[owner]||[]).push(u);
        }
    }
    const posts=[];
    document.querySelectorAll('time[datetime]').forEach(t=>{
        const a=t.closest('a[href*="/post/"]');
        const permalink=a?a.href:null;
        if(!permalink) return;
        const dt=t.getAttribute('datetime');
        let container=t;
        let media_urls=[];
        let postCode = (permalink.match(/\/post\/([^/?#]+)/) || [])[1] || "";
        // poster extraction per container (images + visible posters)
        for(let i=0;i<10 && media_urls.length==0;i++){
            let els=[...container.querySelectorAll('img, video, source')];
            media_urls=els.filter(el=>{
                const s=el.src||el.srcset||"";
                if(!s) return false;
                if(s.includes('t51.2885-19')) return false;
                // Host suffix, not substring: a substring test
                // accepts any host embedding the name
                // (instagram.evil.test). The bare ".mp4"
                // alternative used to be here and bypassed the
                // host check entirely.
                try{
                    const url=new URL(s, location.href);
                    if(url.protocol!=="https:" || url.username || url.password ||
                        (url.port && url.port!=="443")) return false;
                    const host=url.hostname;
                    return [".cdninstagram.com",".cdninstagram.net",".fbcdn.net"]
                        .some(d=>host===d.slice(1)||host.endsWith(d));
                }catch(e){ return false; }
            }).map(el=>el.src||el.srcset.split(' ')[0]);
            if(media_urls.length>0) break;
            container=container.parentElement;
            if(!container) break;
        }
        // merge globally-mapped video urls for this post
        if(postCode && codeVideos[postCode]){
            for(const u of codeVideos[postCode]) media_urls.push(u);
        }
        posts.push({permalink, datetime:dt, media_urls: [...new Set(media_urls)]});
    });
    return posts;
}"""
