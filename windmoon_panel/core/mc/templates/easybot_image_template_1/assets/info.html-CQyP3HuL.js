import{r as l,g as u,c as f,p as i,h as d}from"./options-BfIBRmKs.js";document.addEventListener("DOMContentLoaded",async()=>{try{await y()}catch{}});async function y(){const t=await l(),s=await u();var r=document.getElementById("data-list");if(r.innerHTML="",r.classList.add("grid","grid-cols-2","sm:grid-cols-2","gap-4","p-5"),t.is_bind){await c(async()=>{var e=document.getElementById("title"),a=await i(s.title??"%player_name%你好",t.first_player_name);e.innerHTML=a??"ERR"}),await c(async()=>{if(await d("第一次加入服务器的日子")){var e=Number.parseInt(await i("%player_first_join%",(await l()).first_player_name)),a=new Date(e),o=a.toLocaleString(),n=document.createElement("div");n.innerHTML=`
          <span class="flex items-center">
            <span class="text-2xl colored-icon">第一次加入服务器的日子</span>
          </span>
  
          <span class="flex items-center mt-2">
            <span>${o}</span>
          </span>
        `,n.classList.add("col-span-full","text-center","bg-gray-100","p-4"),r.appendChild(n)}});for(const e of f.slice(1))await c(async()=>{await d(e.name)&&w({content:await g(e),icon:e.icon,color:s.color,size:e.size})})}else await c(async()=>{var e=document.getElementById("title");e.innerHTML=`${t.from_user_id}你好!`}),await c(async()=>{if(await d("第一次加入服务器的日子")){var e=Number.parseInt(await i("%player_first_join%",(await l()).first_player_name)),a=new Date(e),o=a.toLocaleString(),n=document.createElement("div");n.innerHTML=`
          <span class="flex items-center">
            <span class="text-2xl colored-icon">出现错误</span>
          </span>
  
          <span class="flex items-center mt-2">
            <span>请先绑定账号!</span>
          </span>
        `,n.classList.add("col-span-full","text-center","bg-gray-100","p-4"),r.appendChild(n)}});Array.from(document.getElementsByClassName("colored-bg")).forEach(e=>{e.classList.remove("colored-bg"),e.classList.add("bg-"+s.color+"-400")}),Array.from(document.getElementsByClassName("colored-icon")).forEach(e=>{e.classList.remove("colored-icon"),e.classList.add("text-"+s.color+"-400")})}async function g(t){if(t.exec)try{return`${t.name}: ${await t.exec()}`}catch(s){return t.name+": "+s}else return t.name}async function c(t){try{await t()}catch(s){console.error(s)}}function w({content:t,icon:s,color:r,size:e}){const a=Array.from(document.querySelectorAll("#root"));let o;if(a.length>0){const p=a[a.length-1];p.querySelectorAll(".info-data").length<2?o=p:o=m()}else o=m();if(!o){console.error("无法找到或创建目标根元素");return}const n=x(t,s,r,e);o.appendChild(n)}function m(){const t=document.createElement("div");return t.id="root",t.className="p-4 bg-gray-100 rounded-lg shadow-custom",document.getElementById("data-list").appendChild(t),t}function x(t,s,r,e="text-3xl"){const a=document.createElement("span");a.className="flex items-center mb-2 info-data";const o=document.createElement("span");o.className=`${s} ${e} text-${r}-400`;const n=document.createElement("span");return n.className="ml-2 text-gray-700",n.textContent=t,a.appendChild(o),a.appendChild(n),a}
