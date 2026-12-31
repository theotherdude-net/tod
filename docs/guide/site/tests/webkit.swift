// Headless local WKWebView smoke test. Reads only the provided package.
import AppKit
import WebKit
import Foundation

let package=URL(fileURLWithPath:CommandLine.arguments[1]).standardizedFileURL
let width=Int(CommandLine.arguments[2])!
let height=Int(CommandLine.arguments[3])!

@MainActor
final class Probe: NSObject, WKNavigationDelegate {
    var browser: WKWebView!
    var host: NSWindow!
    var index=0,tries=0,expected=0
    func fail(_ reason:String)->Never { print("WebKit error",reason);exit(1) }
    func run(){
        let config=WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.mediaTypesRequiringUserActionForPlayback = []
        browser=WKWebView(frame:NSRect(x:0,y:0,width:width,height:height),configuration:config)
        host=NSWindow(contentRect:NSRect(x:-4000,y:-4000,width:width,height:height),styleMask:[.borderless],backing:.buffered,defer:false)
        host.contentView=browser
        browser.navigationDelegate=self
        browser.loadFileURL(package,allowingReadAccessTo:package.deletingLastPathComponent())
        DispatchQueue.main.asyncAfter(deadline:.now()+100){self.fail("timeout \(self.index)")}
    }
    func webView(_ view: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void){
        guard action.request.url?.isFileURL==true else {decisionHandler(.cancel);return}
        decisionHandler(.allow)
    }
    func webView(_ view: WKWebView,didFinish navigation:WKNavigation!){
        browser.evaluateJavaScript(#"""
        (()=>{
          const q=s=>document.querySelector(s),all=s=>[...document.querySelectorAll(s)]
          const {steps,films,clips}=JSON.parse(q('#guide').textContent)
          const jump=hash=>{
            const a=document.createElement('a')
            a.href=hash;document.body.append(a);a.click();a.remove()
          }
          const frame=()=>{
            const {x,y,width,height}=q('#stage').getBoundingClientRect()
            if(width<100||height<60||x<0||y<0||x+width>innerWidth+1||y+height>innerHeight+1)throw Error('offscreen '+[x,y,width,height])
            return String([x,y,width,height])
          }
          const images=all('article img')
          for(const img of images)img.loading='eager'
          const topics=all('#reference [data-ref]')
          q('video').muted=true
          for(const art of topics){
            jump('#manual/'+art.dataset.ref)
            if(!art.classList.contains('current')||document.documentElement.scrollWidth>innerWidth)throw Error('manual '+art.dataset.ref)
          }
          const locator=()=>[scrollY,document.documentElement.scrollHeight,document.body.scrollHeight,document.body.scrollTop,q('#learn').scrollTop,q('.deck').scrollTop,q('.topbar').getBoundingClientRect().bottom,q('#learn').getBoundingClientRect().y]
          const dimensions=new Set()
          for(const s of steps){
            jump('#'+s.id)
            dimensions.add(frame())
          }
          if(dimensions.size!==1)throw Error('unstable stage '+JSON.stringify([...dimensions]))
          const before=locator()
          const list=[{key:'full',at:0,run(){jump('#'+steps[0].id);q('#watch').click()}}]
          for(const [name] of clips)list.push({key:'full',at:films.full.times[name],run(){q('.tour a[href$="/'+name+'"]').click()}})
          list.push({key:'router',at:0,run(){q('#movies').click();q('.movie:last-child button').click()}})
          const paste=steps.find(s=>s.id==='paste')
          list.push({key:'router',at:films.router.times[paste.scene],run(){jump('#router/'+paste.id);q('#replay').click()}})
          window.startTest=i=>{list[i].run();return !q('#theater').hidden}
          window.readTest=i=>{
            const v=q('#player'), s=list[i], track=[...v.textTracks].find(t=>t.kind==='captions')
            if(track&&track.mode==='disabled')track.mode='hidden'
            const n=images.filter(a=>a.complete&&a.naturalWidth>0).length,cues=track?.cues?.length||0
            const ok=!v.paused&&v.currentTime>=s.at+.06&&v.currentTime<s.at+5&&
             Math.abs(v.duration-films[s.key].duration)<.25&&v.videoWidth>0&&n===images.length&&cues>0&&dimensions.has(frame())
            return JSON.stringify({ok,n,cues,paused:v.paused,w:v.videoWidth,k:s.key,at:s.at,current:v.currentTime,duration:v.duration,hash:location.hash,frame:frame(),source:v.currentSrc.slice(0,5),error:v.error?.message,expected:[...dimensions],before,after:locator()})
          }
          return [innerWidth,innerHeight,topics.length,steps.length,images.length,list.length]
        })()
        """#){value,error in
            if let error=error { self.fail(error.localizedDescription) }
            guard let stats=value as? [Int],stats.count==6,stats[0]==width,stats[1]==height,stats[2]>0,stats[3]>0,stats[4]>0 else {self.fail("layout \(String(describing:value))")}
            print(package.lastPathComponent,stats)
            self.expected=stats[5]
            self.check()
        }
    }
    func check(){
        browser.evaluateJavaScript("startTest(\(index))"){result,error in
            guard result as? Bool == true else {self.fail("player \(String(describing:error))")}
            self.tries=0
            self.poll()
        }
    }
    func poll(){
        DispatchQueue.main.asyncAfter(deadline:.now()+0.36){
            self.browser.evaluateJavaScript("readTest(\(self.index))"){value,error in
                self.tries+=1
                guard let raw=value as? String,let data=raw.data(using:.utf8),let dict=try? JSONSerialization.jsonObject(with:data) as? [String:Any] else{self.fail("sample \(String(describing:error))")}
                if self.tries>24 || dict["error"] != nil {self.fail(raw)}
                guard dict["ok"] as? Bool==true else {self.poll();return}
                print("played",raw)
                self.browser.evaluateJavaScript("document.querySelector('#show-shot').click()"){_,_ in
                    self.index+=1
                    if self.index==self.expected {print("WebKit OK");exit(0)}
                    self.check()
                }
            }
        }
    }
}
MainActor.assumeIsolated {
    let app=NSApplication.shared
    app.setActivationPolicy(.prohibited)
    let test=Probe()
    test.run()
    app.run()
}
